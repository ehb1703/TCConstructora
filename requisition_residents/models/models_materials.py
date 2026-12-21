# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from datetime import date, datetime, timedelta
from markupsafe import Markup
from odoo.tools import html_escape
import json
import logging

_logger = logging.getLogger(__name__)

class requisitionMaterials(models.Model):
    _name = 'requisition.materials'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Requisiciones de Residentes de Obras'

    name = fields.Char(string='Nombre')
    project_id = fields.Many2one('project.project', string='Obra')
    employee_id = fields.Many2one('hr.employee', string='Responsable')
    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    line_ids = fields.One2many('requisition.materials.line', 'req_id', string='Resumen')
    oc_ids = fields.One2many('purchase.order', 'materials_id', string='Ordenes de compra relacionada')
    state = fields.Selection(selection=[('draft','Borrador'), ('send','Enviado'), ('aprobado','Aprobado')],
        string='Estatus', default='draft', tracking=True)
    
    def _empresa_desde_crm(self, project):
        # Empresa concursante del CRM asociado a la obra; False si la obra no tiene lead o el lead no la define
        return project.lead_id.empresa_concursante_id if project and project.lead_id else False

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None):
        user = self.env.user
        # Solo el residente se limita a lo que capturó. Quien procesa las requisiciones (Costos autoriza, Encargado revisa, Compras
        # consolida) las ve todas aunque también tenga Captura. Hallazgo e2e 8-dic-2026: el comprador real (con Captura) veía 0 de 20
        # requisiciones y no podía consolidar (en Odoo 18 este filtro también aplica al LEER un registro: "registros restringidos").
        ve_todas = any(user.has_group(g) for g in (
            'requisition_residents.group_requisition_admin', 'requisition_residents.group_materials_view_all',
            'requisition_residents.group_costos', 'requisition_residents.group_encargado', 'purchase.group_purchase_user'))
        if not ve_todas and user.has_group('requisition_residents.group_requisition_capture'):
            domain = list(domain) + [('create_uid', '=', user.id)]
        return super()._search(domain, offset=offset, limit=limit, order=order)


    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals['name'] = self.env['ir.sequence'].next_by_code('requisition.materials.name')
            employee = self.env['hr.employee'].search([('user_id','=',self.env.user.id)])
            if employee:
                vals['employee_id'] = employee.id
            if vals.get('project_id'):
                empresa = self._empresa_desde_crm(self.env['project.project'].browse(vals['project_id']))
                if empresa:
                    vals['company_id'] = empresa.id
        return super().create(vals_list)

    def write(self, vals):
        # Si cambia la Obra, toma la empresa concursante del CRM cuando exista; si no, conserva la actual
        if 'project_id' in vals and 'company_id' not in vals:
            empresa = self._empresa_desde_crm(self.env['project.project'].browse(vals['project_id'])) if vals['project_id'] else False
            if empresa:
                vals['company_id'] = empresa.id
        return super().write(vals)

    def _post_html(self, title, old_stage=None, new_stage=None):
        parts = [f'<p>{html_escape(title)}</p>']
        if old_stage or new_stage:
            parts.append(
                f'<p>{html_escape(_('De'))} <b>{html_escape((old_stage and old_stage.name) or '-')}</b> '
                f'{html_escape(_('a'))} <b>{html_escape((new_stage and new_stage.name) or '-')}</b>.</p>')

        body = '<div>' + ''.join(parts) + '</div>'
        # Nota interna en el historial. _message_log no exige correo al autor: con message_post, un usuario sin correo (hay uno real en
        # pruebas) no podía enviar la requisición a autorización (hallazgo 21-dic-2026).
        self._message_log(body=Markup(body))


    def _validar_motivo_lineas(self):
        """T0141: el Motivo de cada insumo es obligatorio para enviar la requisición (también las capturadas antes de T0141)."""
        for rec in self:
            sin_motivo = rec.line_ids.filtered(lambda l: not (l.motivo or '').strip())
            if sin_motivo:
                raise UserError(_('Capture el Motivo de cada insumo antes de enviar la requisición %(req)s. Falta en: %(ins)s.',
                                  req=rec.name or '', ins=', '.join(sin_motivo.mapped(lambda l: l.product_id.display_name or '-'))))

    def action_send(self):
        self._validar_motivo_lineas()   # T0141
        emails = set()
        group = self.env.ref('requisition_residents.group_materials_authorize', raise_if_not_found=False)
        if group:
            for user in group.users.filtered(lambda u: u.active and u.partner_id and u.partner_id.email):
                emails.add(user.partner_id.email.strip())

        correos_list = sorted(e for e in emails if '@' in e)
        template = self.env.ref('requisition_residents.mail_tmpl_requisition_materials_solicitud', raise_if_not_found=False)
        try:
            correos = ', '.join(correos_list)
            email_values = {'model': 'requisition_materials', 'email_to': correos}
            template.send_mail(self.id, force_send=True, email_values=email_values)
            self._post_html(_('Se envió correo a: ') + correos)
        except Exception:
            self._post_html(_('Error al enviar el correo'))

        self.state = 'send'


    def action_regresar_borrador(self):
        self.ensure_one()
        confirmadas = self.oc_ids.filtered(lambda o: o.state in ('purchase', 'done'))
        if confirmadas:
            raise UserError(_('No se puede regresar a borrador: existen órdenes de compra ya confirmadas (%s).') % ', '.join(confirmadas.mapped('name')))
        rfqs = self.oc_ids.filtered(lambda o: o.state in ('draft', 'sent'))
        if rfqs:
            nombres = ', '.join(rfqs.mapped('name'))
            rfqs.button_cancel()
            rfqs.sudo().unlink()
            self._post_html(_('Se cancelaron las órdenes de compra generadas: ') + nombres)
        self.state = 'draft'
        self._post_html(_('Requisición regresada a Borrador'))


    def action_confirm(self):
        # Solicitudes de cotización por proveedor (líneas que sí traen proveedor)
        self.env.cr.execute('''SELECT rel.supplier_id FROM requisition_materials_line rml JOIN materials_supplier_rel rel ON rml.ID = rel.MATERIALS_ID
            WHERE rml.REQ_ID = ''' + str(self.id) + ' GROUP BY 1')
        supplier = self.env.cr.dictfetchall()
        for rec in supplier:
            supplier_id = self.env['res.partner'].search([('id','=',rec['supplier_id'])])
            self.action_generar_orden(supplier_id)

        # Solicitud de cotización sin proveedor (líneas sin proveedor) para que compras asigne
        lineas_sin_prov = self.line_ids.filtered(lambda l: not l.supplier_ids)
        if lineas_sin_prov:
            self.action_generar_orden(self.env['res.partner'])

        self.state = 'aprobado'


    def action_generar_orden(self, supplier):
        oc_vals = self.get_orden_default_values(supplier)
        oc_vals_2 = oc_vals[:]
        oc_new = self._create_oc_async(oc_vals=oc_vals_2)
        return oc_new

    def get_orden_default_values(self, supplier=False):
        orders = []
        order_lines = []
        taxes = []
        fpos = self.env['account.fiscal.position'].with_company(self.env.user.company_id)._get_fiscal_position(supplier) if supplier else self.env['account.fiscal.position']
        sequence = self.env['ir.sequence'].next_by_code('purchase.order')
        origin = 'Materiales - ' + self.name
        distribution = {self.project_id.account_id.id: 100}

        for rec in self.line_ids:
            incluir = (supplier.id in rec.supplier_ids.ids) if supplier else (not rec.supplier_ids)
            if incluir:
                taxes = rec.product_id.supplier_taxes_id._filter_taxes_by_company(self.company_id)
                lines = {'name': rec.product_id.name, 'product_uom': rec.product_uom_id.id, 'product_id': rec.product_id.id, 'partner_id': supplier.id, 
                    'company_id': self.env.user.company_id.id, 'currency_id': rec.product_id.currency_id.id, 'state': 'draft', 'product_qty': rec.product_qty, 
                    'price_unit': 0, 'taxes_id': fpos.map_tax(taxes), 'analytic_distribution': distribution}
                order_lines.append((0, 0, lines))

        values = {'materials_id': self.id, 'name': sequence, 'partner_id': supplier.id, 'company_id': self.env.user.company_id.id, 'origin': origin, 
            'currency_id': self.env.user.company_id.currency_id.id, 'user_id': self.env.uid, 'state': 'draft', 'invoice_status': 'no', 'type_purchase': 'mat', 
            'block_id': self.project_id.block_id.id, 'project_id': self.project_id.id, 'order_line': order_lines}
        orders.append(values)
        return orders
    

    def _create_oc_async(self, oc_vals):
        oc_obj = self.env['purchase.order']
        new_oc = oc_obj.create(oc_vals)
        return new_oc


class requisitionMaterialsLine(models.Model):
    _name = 'requisition.materials.line'
    _description = 'Líneas de requisición'

    req_id = fields.Many2one('requisition.materials', readonly=True)
    urgencia = fields.Selection(selection=[('baja','Baja'), ('media','Media'), ('alta','Alta'), ('critica','Critica')],
        string='Urgencia', default='baja')
    product_qty = fields.Float(string='Cantidad', digits='Product Unit of Measure', required=True, readonly=False)
    product_id = fields.Many2one(comodel_name='product.product', string='Material', change_default=True, ondelete='restrict')
    product_uom_id = fields.Many2one(related='product_id.uom_id', string='UdM')
    supplier_ids = fields.Many2many('res.partner', 'materials_supplier_rel', 'materials_id', 'supplier_id', string='Proveedor',  domain="[('is_supplier','=',True)]",)
    motivo = fields.Char(string='Motivo', help='Qué motiva la necesidad de la adquisición.')

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._check_motivo()   # @api.constrains no se dispara si 'motivo' no viene en los valores
        return lines

    @api.constrains('motivo')
    def _check_motivo(self):
        # T0141: obligatorio en cada insumo. Constraint (no required=True en la columna): las líneas antiguas sin motivo no rompen la
        # actualización; esas se detienen al enviar la requisición (_validar_motivo_lineas).
        for line in self:
            if not (line.motivo or '').strip():
                raise ValidationError(_('El Motivo es obligatorio en cada insumo de la requisición (%s).') % (line.product_id.display_name or '-'))


class purchaseOrderInherit(models.Model):
    _inherit = 'purchase.order'

    materials_id = fields.Many2one('requisition.materials', string='Requisición de Materiales')
    type_purchase = fields.Selection(selection_add=[('mat','Materiales')])
    
    @api.depends('lead_id', 'lead_id.empresa_concursante_id', 'materials_id',
        'materials_id.project_id.lead_id.empresa_concursante_id', 'materials_id.company_id')
    def _compute_empresa_solicitante(self):
        # Se calcula con permisos de sistema: la empresa concursante es de otra compañía que el comprador no tiene permitida y,
        # sin esto, la orden no se puede abrir (AccessError en res.company).
        for order in self:
            orden = order.sudo()
            empresa = False
            if orden.lead_id and orden.lead_id.empresa_concursante_id:
                empresa = orden.lead_id.empresa_concursante_id
            elif orden.materials_id:
                # Empresa concursante del CRM de la obra; respaldo a la empresa de la requisición si la obra no tiene lead
                empresa = orden.materials_id.project_id.lead_id.empresa_concursante_id or orden.materials_id.company_id
            order.empresa_solicitante = empresa.partner_id.id if empresa else False
