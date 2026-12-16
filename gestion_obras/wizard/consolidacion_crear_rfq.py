# -*- coding: utf-8 -*-
from collections import OrderedDict

from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class CrearRfqConsolidadaWizard(models.TransientModel):
    """Especificación, paso 3: el comprador selecciona requisiciones autorizadas de distintos frentes del mismo Proyecto Global (Bloque) y genera una 
    Solicitud de Cotización por proveedor y por obra/contrato con las cantidades de todos sus frentes (decisión 9-dic-2026: la orden queda ligada a un 
    contrato, como piden el expediente T0136 y la empresa solicitante). Cada línea de la cotización es un insumo de un frente, con la cuenta analítica 
    "obra,frente" (paso 5: imputación por frente)."""
    _name = 'crear.rfq.consolidada.wizard'
    _description = 'Crear Solicitud de Cotización consolidada'

    linea_ids = fields.Many2many('requisition.materials.line', string='Insumos a cotizar')
    proveedor_ids = fields.Many2many('res.partner', string='Proveedores', domain=[('is_supplier', '=', True)],
        help='Se genera una Solicitud de Cotización por proveedor con todos los insumos seleccionados. Sin proveedor se genera una '
             'para que Compras lo asigne.')
    resumen = fields.Html(string='Resumen', compute='_compute_resumen', sanitize=False)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        lineas = self.env['requisition.materials.line'].browse(res.get('linea_ids') and res['linea_ids'][0][2] or [])
        if 'proveedor_ids' in fields_list and lineas:
            res['proveedor_ids'] = [(6, 0, lineas.mapped('supplier_ids').ids)]
        return res

    @api.depends('linea_ids')
    def _compute_resumen(self):
        for wiz in self:
            filas = Markup('').join(Markup('<tr><td>%s</td><td>%s</td><td class="text-end">%s %s</td></tr>') % (
                g['producto'].display_name, '%s / %s' % (g['obra'].display_name, g['frente'].display_name), g['cantidad'],
                g['producto'].uom_po_id.name or '') for g in wiz._agrupar().values())
            wiz.resumen = Markup('<p><b>%s</b> · %s requisición(es)</p><table class="table table-sm"><thead><tr><th>%s</th><th>%s</th>'
                                 '<th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table>') % (
                ', '.join(wiz.linea_ids.mapped('proyecto_global_id.display_name') or wiz.linea_ids.mapped('obra_id.display_name')) or '-',
                len(wiz.linea_ids.mapped('req_id')), _('Insumo'), _('Obra / Frente'), _('Cantidad'), filas)

    def _agrupar(self):
        """Una línea de cotización por obra, insumo, frente y tipo de requerimiento, con la suma de lo solicitado."""
        grupos = OrderedDict()
        for linea in self.linea_ids.sorted(lambda l: (l.obra_id.id, l.product_id.id, l.frente_id.id, l.id)):
            llave = (linea.obra_id.id, linea.product_id.id, linea.frente_id.id, linea.tipo_requerimiento)
            g = grupos.setdefault(llave, {'obra': linea.obra_id, 'producto': linea.product_id, 'frente': linea.frente_id,
                                          'tipo': linea.tipo_requerimiento,
                                          'cantidad': 0.0, 'lineas': self.env['requisition.materials.line'], 'motivos': []})
            g['cantidad'] += linea.product_qty
            g['lineas'] |= linea
            if linea.motivo_extraordinario and linea.motivo_extraordinario not in g['motivos']:
                g['motivos'].append(linea.motivo_extraordinario)
        return grupos

    def _validar(self):
        lineas = self.linea_ids
        if not lineas:
            raise UserError(_('Seleccione los insumos a cotizar.'))
        no_pendientes = lineas.filtered(lambda l: not l.pendiente_cotizar)
        if no_pendientes:
            raise UserError(_('Solo se cotizan insumos de requisiciones Enviadas a Compras que aún no tienen cotización: %s.')
                            % ', '.join(sorted(set(no_pendientes.mapped('req_id.name')))))
        # Proyecto Global = Bloque; la obra sin bloque es su propio grupo (no se mezcla con otras)
        grupos_globales = {('bloque', l.proyecto_global_id.id) if l.proyecto_global_id else ('obra', l.obra_id.id) for l in lineas}
        if len(grupos_globales) != 1:
            raise UserError(_('La consolidación se hace por Proyecto Global (Bloque): seleccione insumos de un solo bloque. '
                              'Una obra sin bloque se consolida sola.'))
        sin_frente = lineas.filtered(lambda l: not l.frente_id)
        if sin_frente:
            raise UserError(_('Asigne el Bloque / Frente / Contrato a: %s.') % ', '.join(sin_frente.mapped('product_id.display_name')))

    def _distribucion(self, obra, frente):
        # Cuenta Analítica Destino: el frente. Si el frente es de otro plan que la obra, la distribución lleva ambas cuentas
        # (la obra es obligatoria en compras por la regla de N1 de T0110).
        cuenta_obra = obra.account_id
        if not cuenta_obra or frente == cuenta_obra or frente.root_plan_id == cuenta_obra.root_plan_id:
            return {str(frente.id): 100.0}
        return {'%s,%s' % (cuenta_obra.id, frente.id): 100.0}

    def action_generar(self):
        self.ensure_one()
        self._validar()
        requisiciones = self.linea_ids.mapped('req_id')
        empresa = self.env.user.company_id
        grupos = self._agrupar()
        ordenes = self.env['purchase.order']
        obras = self.linea_ids.mapped('obra_id')
        for proveedor, obra in ((p, o) for p in (self.proveedor_ids or [self.env['res.partner']]) for o in obras):
            fpos = self.env['account.fiscal.position'].with_company(empresa)._get_fiscal_position(proveedor) if proveedor \
                else self.env['account.fiscal.position']
            grupos_obra = [g for g in grupos.values() if g['obra'] == obra]
            reqs_obra = requisiciones.filtered(lambda r: r.project_id == obra)
            primera_req = reqs_obra[0] if reqs_obra else False
            lineas_oc = []
            for g in grupos_obra:
                impuestos = g['producto'].supplier_taxes_id._filter_taxes_by_company(empresa)
                lineas_oc.append((0, 0, {'product_id': g['producto'].id, 'name': g['producto'].display_name, 'product_qty': g['cantidad'],
                    'product_uom': g['producto'].uom_po_id.id or g['producto'].uom_id.id, 'price_unit': 0.0, 'taxes_id': fpos.map_tax(impuestos),
                    'tipo_requerimiento': g['tipo'], 'motivo_extraordinario': '\n'.join(g['motivos']) or False, 
                    'analytic_distribution': self._distribucion(obra, g['frente'])}))
            if obra.block_id:
                orden = self.env['purchase.order'].create({'partner_id': proveedor.id, 'company_id': empresa.id, 'currency_id': empresa.currency_id.id, 
                    'user_id': self.env.uid, 'origin': _('Consolidado - %s') % ', '.join(reqs_obra.mapped('name')), 'type_purchase': 'mat', 
                    'block_id': obra.block_id.id, 'project_id': obra.id, 'materials_id': reqs_obra.id if len(reqs_obra) == 1 else False, 
                    'tipo_solicitud': primera_req.tipo_requerimiento.title(), 'no_contrato': obra.lead_id.no_contrato, 'order_line': lineas_oc})
            else:
                orden = self.env['purchase.order'].create({'partner_id': proveedor.id, 'company_id': empresa.id, 'currency_id': empresa.currency_id.id, 
                    'user_id': self.env.uid, 'origin': _('Consolidado - %s') % ', '.join(reqs_obra.mapped('name')), 'type_purchase': 'mat',
                    'project_id': obra.id, 'materials_id': reqs_obra.id if len(reqs_obra) == 1 else False, 'order_line': lineas_oc, 
                    'tipo_solicitud': primera_req.tipo_requerimiento.title(), 'no_contrato': obra.lead_id.no_contrato})
            for linea_oc, g in zip(orden.order_line, grupos_obra):
                linea_oc.sudo().requisicion_line_ids = [(6, 0, g['lineas'].ids)]
            ordenes |= orden
        ordenes._avisar_extraordinario()   # T0142 paso 2: aviso a Precios Unitarios y Compras
        for req in requisiciones.sudo():
            # nota automática en la requisición; el comprador solo tiene lectura de las requisiciones
            req._post_html(_('Compras consolidó sus insumos en: ') + ', '.join(ordenes.mapped('name')))
        return {'type': 'ir.actions.act_window', 'name': _('Solicitudes de cotización consolidadas'), 'res_model': 'purchase.order',
                'view_mode': 'list,form', 'domain': [('id', 'in', ordenes.ids)]}
