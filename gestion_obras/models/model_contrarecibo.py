# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import base64
from lxml import etree

class AccountContrarecibo(models.Model):
    _name = 'account.contrarecibo'
    _description = 'Contra Recibo de Proveedor'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Folio', required=True, copy=False, readonly=True, default=lambda self: _('Nuevo'))
    company_id = fields.Many2one('res.company', string='Compañía', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one('res.currency', related='purchase_id.currency_id', store=True)
    partner_id = fields.Many2one('res.partner', string='Proveedor', required=True, tracking=True)
    # --- 1. Vinculación documental requerida ---
    purchase_id = fields.Many2one('purchase.order', string='Orden de Compra', required=True, 
        domain="[('partner_id', '=', partner_id), ('state', 'in', ('purchase', 'done'))]", tracking=True)
    picking_ids = fields.Many2many('stock.picking', string='Recepciones de Almacén', domain="[('purchase_id', '=', purchase_id), ('state', '=', 'done')]")
    evidencia_servicio = fields.Binary(string='Evidencia de Servicio (Acta / Estimación)')
    evidencia_servicio_filename = fields.Char()
    pdf_file = fields.Binary(string='Factura PDF', required=True, attachment=True)
    pdf_filename = fields.Char()
    xml_file = fields.Binary(string='Factura XML (CFDI)', required=True, attachment=True)
    xml_filename = fields.Char()
    # --- 2. Datos extraídos y validados del CFDI ---
    cfdi_uuid = fields.Char(string='UUID Fiscal', readonly=True, copy=False, tracking=True)
    cfdi_rfc_emisor = fields.Char(string='RFC Emisor', readonly=True)
    cfdi_total = fields.Monetary(string='Total XML', readonly=True)
    # --- 3. Control de montos y parcialidades hasta el 100% ---
    oc_total = fields.Monetary(string='Total Orden de Compra', related='purchase_id.amount_total', store=True)
    monto_programado = fields.Monetary(string='Monto de Contra Recibo', required=True, tracking=True)
    saldo_oc_restante = fields.Monetary(string='Saldo Restante de la OC', compute='_compute_saldo_oc', store=True)
    fecha_programada_pago = fields.Date(string='Fecha Programada de Pago', tracking=True)
    # --- 4. Estado operativo vs. afectación contable ---
    state = fields.Selection([('borrador', 'Borrador'), ('validado', 'Validado'), ('programado', 'Programado (Sin Pasivo)'), 
        ('autorizado_pago', 'Autorizado a Pago'), ('pagado', 'Pagado'), ('cancelado', 'Cancelado'),], string='Estado', default='borrador', required=True, 
        tracking=True)
    # Se vincula únicamente al autorizar el pago
    invoice_id = fields.Many2one('account.move', string='Factura de Proveedor Generada', readonly=True, copy=False)
    payment_state = fields.Selection(related='invoice_id.payment_state', string='Estado de Pago (Factura)', store=True, readonly=True,)
    es_administrativa = fields.Boolean(related='purchase_id.es_administrativa', string='Compra administrativa')
    requiere_contrato = fields.Boolean(string='Requiere contrato', compute='_compute_requiere_contrato')
    contrato_firmado = fields.Binary(string='Contrato firmado', attachment=True, copy=False)
    contrato_firmado_filename = fields.Char()


    _sql_constraints = [('cfdi_uuid_uniq', 'unique(cfdi_uuid, company_id)', 'El UUID de este CFDI ya se encuentra registrado en otro contra recibo.')]

    @api.depends('purchase_id', 'monto_programado', 'state')
    def _compute_saldo_oc(self):
        for rec in self:
            if not rec.purchase_id:
                rec.saldo_oc_restante = 0.0
                continue
            
            otros = self.search([('purchase_id', '=', rec.purchase_id.id), ('state', 'in', ('validado', 'programado', 'autorizado_pago', 'pagado')),
                ('id', '!=', rec.id),])
            comprometido = sum(otros.mapped('monto_programado')) + (rec.monto_programado if rec.state != 'cancelado' else 0.0)
            rec.saldo_oc_restante = rec.oc_total - comprometido


    @api.depends('purchase_id.order_line.product_id')
    def _compute_requiere_contrato(self):
        for rec in self:
            rec.requiere_contrato = any(rec.purchase_id.order_line.product_id.mapped('requiere_contrato'))

    def _parse_and_validate_xml(self):
        # Extrae UUID, RFC, razón social y total del XML para validación fiscal.
        self.ensure_one()
        try:
            xml_bytes = base64.b64decode(self.xml_file)
            root = etree.fromstring(xml_bytes)
        except Exception as exc:
            raise ValidationError(_('El archivo XML no es válido: %s') % exc)

        ns = {'cfdi': 'http://www.sat.gob.mx/cfd/4', 'tfd': 'http://www.sat.gob.mx/TimbreFiscalDigital'}
        emisor = root.find('cfdi:Emisor', ns)
        receptor = root.find('cfdi:Receptor', ns)
        timbre = root.find('.//tfd:TimbreFiscalDigital', ns)

        if emisor is None or receptor is None or timbre is None:
           raise ValidationError(_('El XML no contiene nodos CFDI 4.0 o Timbre Fiscal Digital válidos.'))

        rfc_emisor = emisor.get('Rfc')
        rfc_receptor = receptor.get('Rfc')
        uuid = timbre.get('UUID')
        total_xml = float(root.get('Total', 0.0))

        # Validación de RFC y razón social contra proveedor y compañía
        if self.partner_id.vat and rfc_emisor != self.partner_id.vat:
            raise ValidationError(_('El RFC del XML (%s) no coincide con el del proveedor (%s).') % (rfc_emisor, self.partner_id.vat))
        """if self.company_id.vat and rfc_receptor != self.company_id.vat:
            raise ValidationError(_('El RFC receptor (%s) no coincide con la compañía.') % rfc_receptor) """

        self.write({'cfdi_uuid': uuid, 'cfdi_rfc_emisor': rfc_emisor, 'cfdi_total': total_xml,})


    def action_validar(self):
        # Regla de los 4 elementos (PDF §5): en una compra administrativa además de OC, recepción y XML, la matriz completa y el contrato
        for rec in self.filtered('es_administrativa'):
            if not rec.purchase_id.matriz_admin_completa:
                raise UserError(_('La orden %s no tiene completa la autorización de la matriz de compras.') % rec.purchase_id.name)
            if rec.requiere_contrato and not rec.contrato_firmado:
                raise UserError(_('Elemento 4: adjunte el Contrato firmado (la compra incluye insumos que lo requieren).'))

        # Ejecuta las 4 validaciones documentales antes de pasar a programación.
        for rec in self:
            # 1. Validación de Compra
            if rec.purchase_id.state not in ('purchase', 'done'):
                raise UserError(_('La Orden de Compra debe estar confirmada/autorizada.'))

            # 2. Validación de Recepción (materiales o servicios)
            if not rec.picking_ids and not rec.evidencia_servicio:
                raise UserError(_('Debe vincular una Recepción de Almacén validada o Evidencia de Servicio.'))

            # 3. Validación de Facturación (XML, RFC, UUID)
            rec._parse_and_validate_xml()
            # 4. Validación de Montos (Factura vs OC y límite del 100%)
            if rec.monto_programado <= 0:
               raise UserError(_('El monto del contra recibo debe ser mayor a cero.'))
            if rec.monto_programado > rec.cfdi_total:
               raise UserError(_('El monto programado no puede superar el total del XML.'))
            if rec.saldo_oc_restante < 0:
               raise UserError(_('Los contra recibos acumulados superan el 100% de la Orden de Compra.'))

            if rec.name == _('Nuevo'):
               rec.name = self.env['ir.sequence'].next_by_code('account.contrarecibo') or _('CR/0001')
            rec.state = 'validado'


    def _lineas_factura_admin(self):
        """Factura de una compra administrativa ligada a los renglones de la OC (lo recibido y no facturado), con sus impuestos: así el real del
        Presupuesto Administrativo y el 3-way matching ven la factura."""
        self.ensure_one()
        lineas = []
        for pol in self.purchase_id.order_line.filtered(lambda l: not l.display_type and l.qty_to_invoice > 0):
            lineas.append((0, 0, {'product_id': pol.product_id.id, 'name': pol.name, 'quantity': pol.qty_to_invoice,
                'product_uom_id': pol.product_uom.id, 'price_unit': pol.price_unit, 'tax_ids': [(6, 0, pol.taxes_id.ids)], 'purchase_line_id': pol.id}))
        return lineas

    def action_programar(self):
        # Pasa a estado operativo/programado para Tesorería sin afectar pasivo.
        for rec in self:
            if rec.state != 'validado':
                raise UserError(_('Solo se pueden programar contrarecibos validados.'))
            rec.state = 'programado'

    def action_autorizar_pago(self):
        administrativos = self.filtered('es_administrativa')
        for rec in administrativos:
            if rec.state != 'programado':
                raise UserError(_('El contra recibo debe estar en estado Programado.'))
            lineas = rec._lineas_factura_admin()
            if not lineas:
                raise UserError(_('La orden %s no tiene cantidades recibidas por facturar.') % rec.purchase_id.name)
            """ Compra administrativa: el contrarecibo factura lo recibido y no facturado de la OC (ligado a sus renglones, para el real del presupuesto). Los
            pagos parciales se hacen por recepciones parciales o pagando la factura en partes; por eso el monto del contrarecibo debe ser el total del XML. """
            if float_compare(abs(rec.monto_programado - rec.cfdi_total), 1.0, precision_digits=2) > 0:
                raise UserError(_('Compra administrativa: el monto del contrarecibo (%(m)s) debe ser el total del XML (%(x)s); para pagar en partes, '
                                  'reciba por partes o pague la factura parcialmente.', m=f'{rec.monto_programado:,.2f}', x=f'{rec.cfdi_total:,.2f}'))
            bill = self.env['account.move'].with_context(presupuesto_admin_pasivo=_TOKEN_PASIVO).create({
                'move_type': 'in_invoice', 'partner_id': rec.partner_id.id, 'invoice_date': fields.Date.context_today(rec),
                'ref': f'{rec.name} / {rec.cfdi_uuid}', 'purchase_id': rec.purchase_id.id, 'currency_id': rec.purchase_id.currency_id.id,
                'invoice_line_ids': lineas})
            if float_compare(abs(bill.amount_total - rec.cfdi_total), 1.0, precision_digits=2) > 0:
                raise UserError(_('El total del XML (%(x)s) no coincide con lo recibido por facturar de la orden (%(f)s): revise la factura o la recepción.',
                                  x=f'{rec.cfdi_total:,.2f}', f=f'{bill.amount_total:,.2f}'))
            self.env['ir.attachment'].create([{'name': rec.pdf_filename or f'{rec.name}.pdf', 'datas': rec.pdf_file, 'res_model': 'account.move',
                                               'res_id': bill.id}, {'name': rec.xml_filename or f'{rec.name}.xml', 'datas': rec.xml_file,
                                               'res_model': 'account.move', 'res_id': bill.id}])
            bill.with_context(presupuesto_admin_pasivo=_TOKEN_PASIVO).action_post()
            rec.write({'invoice_id': bill.id, 'state': 'autorizado_pago'})

        # Al autorizar el pago, crea y confirma la factura de proveedor por el monto del contra recibo para habilitar el pago parcial/lote y el traslado CABA.
        for rec in self:
            if rec.state != 'programado':
                raise UserError(_('El contra recibo debe estar en estado Programado.'))

            # Generación controlada del documento contable hasta la autorización
            bill_vals = {'move_type': 'in_invoice', 'partner_id': rec.partner_id.id, 'invoice_date': fields.Date.context_today(rec), 
                'ref': f'{rec.name} / {rec.cfdi_uuid}', 'purchase_id': rec.purchase_id.id, 
                'invoice_line_ids': [(0, 0, {'name': _('Liquidación parcial/total Contrarrecibo %s') % rec.name, 'quantity': 1.0, 
                    'price_unit': rec.monto_programado,})],}
            if rec.purchase_id.project_id.account_id:
                bill_vals['invoice_line_ids'][0][2]['analytic_distribution'] = {str(rec.purchase_id.project_id.account_id.id): 100}

            bill = self.env['account.move'].create(bill_vals)
            # Adjuntar PDF y XML al chatter de la factura
            self.env['ir.attachment'].create([{'name': rec.pdf_filename or f'{rec.name}.pdf', 'datas': rec.pdf_file, 
                'res_model': 'account.move', 'res_id': bill.id}, {'name': rec.xml_filename or f'{rec.name}.xml', 'datas': rec.xml_file, 
                'res_model': 'account.move', 'res_id': bill.id},])
            bill.action_post()
            rec.write({'invoice_id': bill.id, 'state': 'autorizado_pago'})


    def action_marcar_pagado(self):
        # Cierra el contrarrecibo al conciliarse la factura con un pago o lote.
        for rec in self:
            if rec.state == 'autorizado_pago':
                rec.state = 'pagado'
                rec.message_post(body=_('Contrarrecibo marcado como Pagado automáticamente al conciliarse la factura %s.') % rec.invoice_id.display_name)

    def action_revertir_a_autorizado(self):
        # Revierte el estado si se rompe la conciliación de la factura.
        for rec in self:
            if rec.state == 'pagado':
                rec.state = 'autorizado_pago'
                rec.message_post(body=_('Se revirtió a Autorizado a Pago porque la factura %s dejó de estar conciliada.') % rec.invoice_id.display_name)


class AccountMove(models.Model):
    _inherit = 'account.move'

    contrarecibo_ids = fields.One2many('account.contrarecibo', 'invoice_id', string='Contrarrecibos Vinculados', readonly=True)

    def _compute_payment_state(self):
        super()._compute_payment_state()
        for move in self:
            if move.move_type != 'in_invoice' or not move.contrarecibo_ids:
                continue

            # Cuando la factura queda totalmente conciliada (pago individual o lote)
            if move.payment_state == 'paid':
                a_pagar = move.contrarecibo_ids.filtered(lambda c: c.state == 'autorizado_pago')
                if a_pagar:
                    a_pagar.action_marcar_pagado()
            elif move.payment_state in ('not_paid', 'partial', 'in_payment'):
                pagados = move.contrarecibo_ids.filtered(lambda c: c.state == 'pagado')
                if pagados:
                    pagados.action_revertir_a_autorizado()

        """ Nota sobre in_payment vs. paid : Si en tu operación deseas que el contra recibo cambie a pagado desde que Tesorería valida el pago o lote (antes 
        de conciliar el extracto bancario), basta con cambiar la condición a if move.payment_state in ('paid', 'in_payment'):. Mantenerlo únicamente en
        'paid' garantiza que el contra recibo solo se cierre tras la conciliación bancaria real. """


    def _post(self, soft=True):
        # El pasivo de una compra administrativa solo nace de un contrarecibo autorizado (regla de los 4 elementos, PDF §5)
        if self.env.context.get('presupuesto_admin_pasivo') is not _TOKEN_PASIVO:
            for move in self.filtered(lambda m: m.move_type == 'in_invoice' and not m.contrarecibo_ids):   # la ya generada se puede re-publicar
                admin = move.invoice_line_ids.filtered(lambda l: l.purchase_line_id.order_id.es_administrativa
                                                       or (not l.purchase_line_id and l.product_id.presupuesto_administrativo))
                if admin:
                    raise UserError(_('La factura %(f)s es de una compra administrativa: el gasto administrativo se compra con Orden de Compra '
                                      'y su factura se registra desde el Contrarecibo (OC autorizada, XML, recepción y, si aplica, contrato '
                                      'firmado). Descarte esta factura y capture el contrarecibo.', f=move.name or move.ref or ''))
        return super()._post(soft=soft)
