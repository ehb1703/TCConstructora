# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError
import json
import logging

_logger = logging.getLogger(__name__)

class purchaseOrderInherit(models.Model):
    _inherit = 'purchase.order'

    @api.depends('block_id')
    def _compute_domain_obra(self):
        lista = []
        for record in self:
            if record.block_id:
                for rec in record.block_id.project_ids:
                    lista.append(rec.id)
            else:
                registro = self.env['project.project'].search([])
                for rec in registro:
                    lista.append(rec.id)

            record.obra_domain = json.dumps([('id', 'in', lista)])


    lead_id = fields.Many2one('crm.lead', string='Oportunidad')
    partner_id = fields.Many2one(required=False)  # Solicitud de cotización puede existir sin proveedor; obligatorio al confirmar (button_confirm)
    type_purchase = fields.Selection(selection=[('bases','Bases de Licitación'), ('ins', 'Insumos'), ('esp', 'Trabajos especiales')],
            string='Tipo de Compra')
    empresa_solicitante = fields.Many2one('res.partner', string='Empresa solicitante', compute='_compute_empresa_solicitante', store=False)
    bitacora_ids = fields.One2many('purchase.order.bitacora', 'order_id', string='Bitácora')
    folder_id = fields.Many2one('documents.document', string='Carpeta de documentos', readonly=True)
    comprador_id = fields.Many2one('hr.employee', string='Comprador', domain="[('department_id.name', 'ilike', 'compras')]",
        help='Persona de Compras que gestiona esta solicitud. Al asignarla se registra en la bitácora y en Consulta de asignación.')
    block_id = fields.Many2one('project.blocks', string='Bloque')
    obra_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_obra)
    no_contrato = fields.Char(string='No. de Contrado')
    tipo_solicitud = fields.Char(string='Tipo de Solicitud', default='Ordinaria')

    STATES_LABELS = {'draft': 'Solicitud de cotización', 'sent': 'Solicitud de cotización enviada', 'purchase': 'Orden de compra', 'done': 'Bloqueado',
        'cancel': 'Cancelado'}

    @api.depends('lead_id', 'lead_id.empresa_concursante_id')
    def _compute_empresa_solicitante(self):
        for order in self:
            if order.lead_id and order.lead_id.empresa_concursante_id:
                order.empresa_solicitante = order.lead_id.empresa_concursante_id.partner_id
            else:
                order.empresa_solicitante = False

    @api.onchange('project_id', 'lead_id')
    def onchange_name(self):
        no_contrato = ''
        if self.project_id:
            no_contrato = self.project_id.lead_id.no_contrato
        if self.lead_id:
            no_contrato = self.lead_id.no_contrato
        self.no_contrato = no_contrato

    def get_empresa_reporte(self):
        self.ensure_one()
        if self.type_purchase == 'bases' and self.lead_id and self.lead_id.empresa_concursante_id:
            return self.lead_id.empresa_concursante_id
        return self.company_id

    def action_print_order(self):
        self.ensure_one()
        return self.env.ref('purchase.action_report_purchase_order').report_action(self)

    def action_comparativo(self):
        if not self.lead_id:
            raise UserError(_('Esta solicitud no tiene una oportunidad vinculada.'))
        cotizaciones = self.env['purchase.order'].search([('lead_id', '=', self.lead_id.id), ('type_purchase', '=', 'ins'), ('state', '=', 'sent'),
            ('mail_reception_confirmed', '=', True)])
        if not cotizaciones:
            raise UserError(_('No se puede generar el Cuadro Comparativo.\n\n'
                'No existen cotizaciones que cumplan con todos los requisitos:\n'
                '  • Tipo de movimiento: Insumos\n'
                '  • Estado: Solicitud de cotización enviada\n'
                '  • Confirmación de recepción: marcada'))

        url = '/web/binary/purchase_cuadro_comparativo?&lead=%s' % self.lead_id.id
        return {'type': 'ir.actions.act_url', 'url': url, 'target': 'new'}


    def generate_purchase_order(self):
        rfq_to_merge = self.filtered(lambda r: r.state in ['sent'] and r.type_purchase == 'ins')
        if len(rfq_to_merge.lead_id) > 1:
            raise UserError(_('Existen diferentes Oportunidades en la acción, favor de revisar.'))
        if not rfq_to_merge.lead_id:
            raise UserError(_('Las ordenes de compra seleccionadas no cumplen con los requisitos para esta acción, favor de revisar.'))

        faltantes = self.search([('id','not in',rfq_to_merge.ids), ('lead_id','=',rfq_to_merge.lead_id.id), ('state','=','sent'), ('type_purchase','=','ins')])
        if faltantes:
            raise UserError(_('Faltan ordenes de compra relacionadas de seleccionar.'))

        if rfq_to_merge:
            action = {
                'name': _('Confirmar Ordenes - Tipo'),
                'type': 'ir.actions.act_window',
                'view_type': 'form',
                'view_mode': 'form',
                'res_model': 'purchase.confirm.order',
                'view_id': self.env.ref('project_extra.view_order_conf_type').id,
                'context': {'orders': rfq_to_merge.ids},
                'target': 'new'}
            return action

    def _check_bases_payment_status(self):
        # Verifica si las facturas de bases de licitación están pagadas y actualiza el CRM
        for order in self:
            if order.type_purchase == 'bases' and order.lead_id:
                invoices = order.invoice_ids.filtered(lambda inv: inv.state == 'posted')
                if invoices:
                    all_paid = all(inv.payment_state == 'paid' for inv in invoices)
                    if all_paid and not order.lead_id.bases_pagado:
                        order.lead_id.sudo().write({'bases_pagado': True})

    def _get_or_create_folder(self, parent_id, name):
        folder = self.env['documents.document'].sudo().search([('type', '=', 'folder'), ('name', '=', name), ('folder_id', '=', parent_id),], limit=1)
        if not folder:
            folder = self.env['documents.document'].sudo().create({'name':name, 'type':'folder', 'folder_id':parent_id, 'access_internal': 'edit'})
        return folder

    def _expediente_es_de_obra(self):
        return bool(self.project_id and self.project_id.account_id)

    def _crear_carpeta_documentos(self):
        # T0136: la carpeta COMPRAS/<orden>/FACTURAS queda solo para órdenes sin obra; los comprobantes de las órdenes de obra se
        # archivan en el expediente digital del contrato (07. Comprobantes Fiscales y Facturación)
        for order in self.filtered(lambda o: not o._expediente_es_de_obra()):
            compras_folder = self.env['documents.document'].sudo().search([('type', '=', 'folder'), ('name', '=', 'COMPRAS'), ('folder_id', '=', False),],
                limit=1)
            if not compras_folder:
                compras_folder = self.env['documents.document'].sudo().create({'name': 'COMPRAS', 'type': 'folder', 'folder_id': False, 'access_internal': 'edit'})

            order_folder = self._get_or_create_folder(compras_folder.id, order.name)
            self._get_or_create_folder(order_folder.id, 'FACTURAS')
            order.sudo().write({'folder_id': order_folder.id})


    def button_confirm(self):
        for order in self:
            if not order.partner_id:
                raise UserError(_('Debe asignar un proveedor antes de confirmar la orden de compra %s.') % (order.name or ''))
        res = super().button_confirm()
        self._crear_carpeta_documentos()
        return res

    def action_ver_documentos(self):
        self.ensure_one()
        # La acción se lee con _for_xml_id: con env.ref().read() los compradores sin el grupo Proyecto / Usuario recibían 'Error de acceso'
        action = self.env['ir.actions.act_window']._for_xml_id('documents.document_action')
        if self._expediente_es_de_obra():
            # T0136: orden de una obra -> 07. Comprobantes Fiscales y Facturación del expediente digital del contrato
            carpeta = self.env['expediente.digital'].subcarpeta(self.project_id, '07')
            action['name'] = 'Expediente digital - %s - %s' % (self.project_id.name, self.name)
        else:
            if not self.folder_id:
                self._crear_carpeta_documentos()
            carpeta = self.folder_id
            action['name'] = 'Documentos - %s' % (self.name or '')
        # Abre la app de Documentos con la carpeta (mismo patrón que CRM) y permite subir/arrastrar archivos dentro de ella
        action['domain'] = [('folder_id', 'child_of', carpeta.id)]
        action['context'] = {'default_folder_id': carpeta.id, 'searchpanel_default_folder_id': carpeta.id,
                             'default_res_model': 'purchase.order', 'default_res_id': self.id}
        return action

    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        # Deja rastro en la Bitácora cuando se envía el correo al proveedor (mensaje tipo comment dirigido al proveedor)
        if message and self.partner_id and message.message_type == 'comment' and self.partner_id.id in message.partner_ids.ids:
            self.env['purchase.order.bitacora'].create({'order_id': self.id, 'fecha': fields.Datetime.now(), 'usuario': self.env.user.name,
                'etapa_anterior': self.STATES_LABELS.get(self.state, self.state),
                'etapa_nueva': _('Correo enviado al proveedor: %s') % (self.partner_id.name or '')})
        return message

    def write(self, vals):
        old_states = {order.id: order.state for order in self} if 'state' in vals else {}
        old_compradores = {order.id: order.comprador_id.id for order in self} if 'comprador_id' in vals else {}
        res = super().write(vals)
        if 'state' in vals:
            for order in self:
                old_state = old_states[order.id]
                if old_state != order.state:
                    self.env['purchase.order.bitacora'].create({'order_id':order.id, 'fecha':fields.Datetime.now(), 'usuario':self.env.user.name,
                        'etapa_anterior':order.STATES_LABELS.get(old_state, old_state), 'etapa_nueva':order.STATES_LABELS.get(order.state, order.state)})
        if 'comprador_id' in vals:
            for order in self:
                if order.comprador_id.id != old_compradores.get(order.id):
                    order._sincronizar_asignacion()
                    order._notificar_comprador()
        return res

    def _sincronizar_asignacion(self):
        # Refleja el comprador en Consulta de asignación (purchase.asignacion); sus hooks registran la bitácora
        self.ensure_one()
        if not self.comprador_id:
            return
        asign = self.env['purchase.asignacion'].search([('referencia_id', '=', self.id)], limit=1)
        if asign:
            if asign.nombre_id != self.comprador_id:
                asign.nombre_id = self.comprador_id
        else:
            self.env['purchase.asignacion'].create({'referencia_id': self.id, 'nombre_id': self.comprador_id.id})

    def _notificar_comprador(self):
        # Envía correo de notificación de asignación al comprador
        self.ensure_one()
        if not self.comprador_id:
            return
        correo = self.comprador_id.work_email or (self.comprador_id.user_id.partner_id.email if self.comprador_id.user_id else False)
        template = self.env.ref('project_extra.mail_tmpl_purchase_comprador', raise_if_not_found=False)
        if not template or not correo:
            self.message_post(body=_('No se pudo notificar al comprador %s: sin correo o plantilla.') % self.comprador_id.name,
                message_type='comment', subtype_xmlid='mail.mt_note')
            return
        template.send_mail(self.id, force_send=True, email_values={'email_to': correo})
        self.message_post(body=_('Se notificó la asignación al comprador: %s (%s)') % (self.comprador_id.name, correo),
            message_type='comment', subtype_xmlid='mail.mt_note')


class AccountMoveInherit(models.Model):
    _inherit = 'account.move'

    def write(self, vals):
        res = super(AccountMoveInherit, self).write(vals)
        if 'payment_state' in vals:
            for move in self:
                if move.move_type == 'in_invoice' and move.payment_state == 'paid':
                    purchase_orders = self.env['purchase.order'].search([('invoice_ids','in',move.id), ('type_purchase','=','bases'), ('lead_id','!=',False)])
                    for po in purchase_orders:
                        po._check_bases_payment_status()
        return res


class purchaseOrderLineInherit(models.Model):
    _inherit = 'purchase.order.line'

    active = fields.Boolean(string='Activo', default=True)


class purchaseRequisitionInherit(models.Model):
    _inherit = 'purchase.requisition'

    description_contract = fields.Char(string='Descripción')
    doctos_delivered = fields.Char(string='Documentos a entregar')
    retencion = fields.Float(string='% de retención')
    schedule = fields.Char(string='Horario de entrega')
    warranty_period = fields.Char(string='Periodo de garantía')
    signature_date = fields.Date(string='Fecha de firma del contrato')


class PurchaseAsignacion(models.Model):
    _name = 'purchase.asignacion'
    _description = 'Asignación de solicitudes de cotización'
    _order = 'fecha_asignacion desc'

    nombre_id = fields.Many2one('hr.employee', string='Nombre',
        domain="[('department_id.name', 'ilike', 'compras')]")
    referencia_id = fields.Many2one('purchase.order', string='Referencia',
        domain="['|', ('lead_id', '!=', False), ('project_id', '!=', False)]")
    fecha_asignacion = fields.Date(string='Fecha de asignación', default=fields.Date.context_today)
    fecha_limite = fields.Datetime(string='Fecha límite', related='referencia_id.date_order', readonly=True)
    observaciones = fields.Char(string='Observaciones')

    def _registrar_bitacora(self, order, etapa_anterior, etapa_nueva):
        if order:
            self.env['purchase.order.bitacora'].create({
                'order_id': order.id,
                'fecha': fields.Datetime.now(),
                'usuario': self.env.user.name,
                'etapa_anterior': etapa_anterior,
                'etapa_nueva': etapa_nueva,
            })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            if rec.referencia_id and rec.nombre_id:
                self._registrar_bitacora(
                    rec.referencia_id,
                    etapa_anterior=rec.referencia_id.STATES_LABELS.get(rec.referencia_id.state, rec.referencia_id.state),
                    etapa_nueva='Asignada a: ' + rec.nombre_id.name,
                )
        return records

    def write(self, vals):
        old_nombres = {rec.id: rec.nombre_id.name for rec in self} if 'nombre_id' in vals else {}
        res = super().write(vals)
        if 'nombre_id' in vals:
            for rec in self:
                old_nombre = old_nombres.get(rec.id, '')
                new_nombre = rec.nombre_id.name if rec.nombre_id else ''
                if old_nombre != new_nombre and rec.referencia_id:
                    self._registrar_bitacora(
                        rec.referencia_id,
                        etapa_anterior='Asignada a: ' + old_nombre if old_nombre else 'Sin asignar',
                        etapa_nueva='Reasignada a: ' + new_nombre if new_nombre else 'Sin asignar',
                    )
        return res


class PurchaseOrderBitacora(models.Model):
    _name = 'purchase.order.bitacora'
    _description = 'Bitácora de solicitudes de cotización'
    _order = 'fecha asc'

    order_id = fields.Many2one('purchase.order', string='Solicitud', required=True, ondelete='cascade')
    fecha = fields.Datetime(string='Fecha', default=fields.Datetime.now, readonly=True)
    usuario = fields.Char(string='Usuario', readonly=True)
    etapa_anterior = fields.Char(string='Etapa anterior', readonly=True)
    etapa_nueva = fields.Char(string='Etapa nueva', readonly=True)
    motivo_id = fields.Many2one('crm.revert.reason', string='Motivo', domain="[('tipo', '=', 'av')]")
    observaciones = fields.Char(string='Observaciones')
