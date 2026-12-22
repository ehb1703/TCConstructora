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
    _name = 'requisition.request.concept'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Solicitud de conceptos extraordinarios'
    _rec_names_search = ['codigo', 'description']

    @api.depends('codigo', 'description')
    def _compute_display_name(self):
        # nombre legible (antes: 'requisition.request.concept,29' en el título y en el asistente del catálogo)
        for rec in self:
            rec.display_name = ' - '.join(x for x in (rec.codigo, rec.description) if x) or _('Concepto extraordinario')

    @api.depends('tipo')
    def _compute_domain_project(self):
        lista = []
        for record in self:
            if self.env.user.has_group('requisition_residents.group_requisition_admin'):
                projects = self.env['project.project'].search([('stage_id.name','!=','Cancelada')])
                for x in projects:
                    lista.append(x.id)
            else:
                employee = self.env['hr.employee'].search([('user_id','=',self.env.user.id)])
                residentes = self.env['project.residents'].search([('resident_id','=',employee.id)])
                for x in residentes:
                    lista.append(x.project_id.id)
            record.project_domain = json.dumps([('id', 'in', lista)])

    tipo = fields.Selection(selection=[('concepto','Destajo'), ('insumo','Insumo')],
        string='Tipo de concepto', tracking=True)
    codigo = fields.Char(string='Codigo')
    description = fields.Char(string='Descripción')
    motivo = fields.Char(string='Motivo', tracking=True, help='Qué motiva la necesidad de la adquisición.')
    project_id = fields.Many2one('project.project', string='Obra')
    project_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_project)
    product_id = fields.Many2one('product.template', string='Concepto')
    uom_id = fields.Many2one('uom.uom', string='Unidad de medida')
    price = fields.Float(string='Precio')
    state = fields.Selection(selection=[('draft','Borrador'), ('revision','Revision'), ('costos','Costos'), ('aprobado','Aprobado')],
        string='Estatus', default='draft', tracking=True)
    # T0137 (ajuste 18-dic-2026): el insumo aprobado queda en el Catálogo de Insumos con su clasificación y Clave TC (como en CRM)
    clave_insumo_tc = fields.Char(related='product_id.clave_insumo_tc', string='Clave Insumo TC')
    tipo_insumo_id = fields.Many2one(related='product_id.tipo_insumo_id', string='Tipo de insumo')
    categoria_insumo_id = fields.Many2one(related='product_id.categoria_insumo_id', string='Categoría de insumo')
    familia_insumo_id = fields.Many2one(related='product_id.familia_insumo_id', string='Familia')

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None):
        """if self.env.user.login == 'admin':
            return super()._search(domain, offset=offset, limit=limit, order=order)"""

        # El residente solo ve los conceptos que capturó. Quien los revisa o aprueba (Encargado, Costos, Administrador) ve todos aunque
        # también tenga Captura (atorres, el usuario real de Costos, la tiene); el filtro se suma a la búsqueda en lugar de reemplazarla.
        user = self.env.user
        revisa = any(user.has_group(g) for g in ('requisition_residents.group_requisition_admin', 'requisition_residents.group_encargado',
                                                  'requisition_residents.group_costos'))
        if not revisa and user.has_group('requisition_residents.group_requisition_capture'):
            domain = list(domain) + [('create_uid', '=', user.id)]

        return super()._search(domain, offset=offset, limit=limit, order=order)
        

    def _post_html(self, title, old_stage=None, new_stage=None):
        parts = [f'<p>{html_escape(title)}</p>']
        if old_stage or new_stage:
            parts.append(
                f'<p>{html_escape(_('De'))} <b>{html_escape((old_stage and old_stage.name) or '-')}</b> '
                f'{html_escape(_('a'))} <b>{html_escape((new_stage and new_stage.name) or '-')}</b>.</p>')

        body = '<div>' + ''.join(parts) + '</div>'
        self.message_post(body=Markup(body), message_type='comment', subtype_xmlid='mail.mt_note')


    def action_review(self):
        emails = set()
        group = self.env.ref('requisition_residents.group_encargado', raise_if_not_found=False)
        if group:
            for user in group.users.filtered(lambda u: u.active and u.partner_id and u.partner_id.email):
                emails.add(user.partner_id.email.strip())
        else:
            raise ValidationError('No hay usuarios asignados al grupo correspondiente. Favor de revisar con el administrador.')

        correos_list = sorted(e for e in emails if '@' in e)
        template = self.env.ref('requisition_residents.mail_tmpl_requisition_concept_solicitud', raise_if_not_found=False)
        try:
            correos = ', '.join(correos_list)
            email_values = {'model': 'requisition_request_concept', 'email_to': correos}
            template.send_mail(self.id, force_send=True, email_values=email_values)
            self._post_html(_('Se envió correo a: ') + correos)
        except Exception:
            self._post_html(_('Error al enviar el correo'))

        self.state = 'revision'


    def action_costos(self):
        emails = set()
        group = self.env.ref('requisition_residents.group_costos', raise_if_not_found=False)
        if group:
            for user in group.users.filtered(lambda u: u.active and u.partner_id and u.partner_id.email):
                emails.add(user.partner_id.email.strip())
        else:
            raise ValidationError('No hay usuarios asignados al grupo correspondiente. Favor de revisar con el administrador.')

        correos_list = sorted(e for e in emails if '@' in e)
        template = self.env.ref('requisition_residents.mail_tmpl_requisition_concept_costos', raise_if_not_found=False)
        try:
            correos = ', '.join(correos_list)
            email_values = {'model': 'requisition_request_concept', 'email_to': correos}
            template.send_mail(self.id, force_send=True, email_values=email_values)
            self._post_html(_('Se envió correo a: ') + correos)
        except Exception:
            self._post_html(_('Error al enviar el correo'))

        self.state = 'costos'


    def action_confirm(self):
        # T0137: un INSUMO se aprueba con el asistente de alta del Catálogo (mismas reglas que CRM); el Destajo sigue igual
        if self.tipo == 'insumo':
            self.ensure_one()
            if self.state != 'costos':
                raise UserError(_('El concepto se aprueba en la etapa Costos.'))
            if not (self.description and self.uom_id):
                raise UserError(_('Capture la descripción y la unidad de medida del insumo antes de aprobarlo.'))
            return {'type': 'ir.actions.act_window', 'name': _('Alta del insumo en el Catálogo'), 'res_model': 'catalogo.alta.wizard',
                    'view_mode': 'form', 'target': 'new', 'context': {'default_concepto_id': self.id}}
        concepto = self.env['product.template'].search([('name','=',self.description)])
        if not concepto:
            cat = self.env['product.category'].search([('name','=','All')])
            if self.tipo == 'concepto':
                purchase = False
                sale = True
                iva = self.env['account.tax'].search([('name','=','16%'),('type_tax_use','=','sale')])
                type = 'service'
            else:
                purchase = True
                sale = False
                iva = self.env['account.tax'].search([('name','=','16%'),('type_tax_use','=','purchase')])
                type = 'consu'

            # el producto lo crea el sistema: con valoración automática, fijar el costo exige permisos contables que Costos no tiene
            concepto = self.env['product.template'].sudo().create({'categ_id':cat.id, 'uom_id':self.uom_id.id, 'uom_po_id':self.uom_id.id, 
                'type':type, 'default_code':self.codigo, 'name':self.description, 'purchase_ok':purchase, 'sale_ok':sale, 'list_price':self.price, 
                'standard_price':self.price, 'supplier_taxes_id':[(6, 0, iva.ids)], 'active':True,})

        self.product_id = concepto.id
        self.state = 'aprobado'

    def _aprobar_con_insumo(self, producto):
        """T0137: liga el concepto al insumo del catálogo y aprende el código de la obra como equivalencia (igual que CRM: el código de
        obra no se vuelve referencia interna, que en el catálogo es la Clave TC)."""
        self.ensure_one()
        if not producto:
            raise UserError(_('No se obtuvo el insumo del catálogo para el concepto %s.') % (self.description or ''))
        Eq, motor = self.env['catalogo.equivalencia'].sudo(), self.env['catalogo.motor']
        lead = self.project_id.sudo().lead_id   # solo lectura: Costos no tiene acceso a CRM (perfil real atorres)
        fuente = lead.fuente_catalogo or self.project_id.name or _('CONCEPTOS EXTRAORDINARIOS')
        cod = motor.normalizar(self.codigo)
        if cod:
            existe = Eq.search([('fuente_norm', '=', motor.normalizar(fuente)), ('codigo_norm', '=', cod)], limit=1)
            if existe and existe.product_tmpl_id != producto:
                raise UserError(_('El código %(c)s de %(f)s ya apunta a %(p)s: elija ese insumo o revise el código.',
                                  c=self.codigo, f=fuente, p=existe.product_tmpl_id.display_name))
            if not existe:
                Eq.create({'fuente': fuente, 'codigo_externo': self.codigo, 'descripcion_externa': self.description or self.codigo,
                           'unidad_externa': self.uom_id.name, 'product_tmpl_id': producto.id, 'lead_id': lead.id})
        self.write({'product_id': producto.id, 'state': 'aprobado'})
        self._message_log(body=_('Aprobado como insumo del catálogo %(p)s (Clave TC %(c)s).', p=producto.display_name,
                                 c=producto.clave_insumo_tc or '-'))
