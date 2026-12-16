# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
import json

TIPOS_REQUERIMIENTO = [('ordinario', 'Ordinario'), ('extraordinario', 'Extraordinario')]
# Matriz de validaciones, Residente de Obra: "seleccionar el motivo (Cambio de especificación, Solicitud del cliente, Ajuste en sitio)";
# con "Otro" el residente escribe el motivo
MOTIVOS = [('cambio_especificacion', 'Cambio de especificación'), ('solicitud_cliente', 'Solicitud del cliente'),
           ('ajuste_sitio', 'Ajuste en sitio'), ('otro', 'Otro')]
# El proceso anterior escribía estos estados; se traducen a los de la especificación
ESTADOS_ANTERIORES = {'send': 'in_approval', 'aprobado': 'sent_purchase'}
GRUPO_COSTOS = 'requisition_residents.group_costos'


class RequisitionMaterials(models.Model):
    _inherit = 'requisition.materials'

    # Estados de la especificación (Alcance - Flujo de Aprobaciones)
    state = fields.Selection(selection=[('draft', 'Borrador'), ('in_approval', 'En Autorización'), ('approved', 'Autorizado'),
                                        ('sent_purchase', 'Enviado a Compras')], string='Estatus', default='draft', tracking=True)
    proyecto_global_id = fields.Many2one('project.blocks', string='Bloque', 
        help='Identifica la obra o desarrollo general que agrupa frentes o contratos independientes.')
    # Regla 3: la requisición es extraordinaria si alguna de sus líneas lo es
    tipo_requerimiento = fields.Selection(TIPOS_REQUERIMIENTO, string='Tipo de Requerimiento', compute='_compute_tipo_requerimiento', store=True)
    orden_compra_ids = fields.Many2many('purchase.order', string='Órdenes de compra', compute='_compute_orden_compra_ids')
    dictamen_id = fields.Many2many(comodel_name='ir.attachment', string='Dictamen Técnico')

    @api.depends('line_ids.tipo_requerimiento')
    def _compute_tipo_requerimiento(self):
        for rec in self:
            extra = any(l.tipo_requerimiento == 'extraordinario' for l in rec.line_ids)
            rec.tipo_requerimiento = 'extraordinario' if extra else 'ordinario'

    def _compute_orden_compra_ids(self):
        for rec in self:
            rec.orden_compra_ids = rec.oc_ids | rec.line_ids.mapped('compra_line_ids.order_id')

    def write(self, vals):
        if vals.get('state') in ESTADOS_ANTERIORES:
            vals = dict(vals, state=ESTADOS_ANTERIORES[vals['state']])
        return super().write(vals)

    def _correos_grupo(self, xmlid):
        grupo = self.env.ref(xmlid, raise_if_not_found=False)
        usuarios = grupo.users.filtered(lambda u: u.active and u.partner_id.email) if grupo else self.env['res.users']
        return sorted({u.partner_id.email.strip() for u in usuarios if '@' in u.partner_id.email})

    def action_send(self):
        # Borrador -> En Autorización: avisa a Costos, que es quien autoriza (Regla 3: "Autorizado por Costos")
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Solo se envían a autorización las requisiciones en Borrador.'))
            if not rec.line_ids:
                raise UserError(_('Agregue al menos un insumo a la requisición.'))
            rec._validar_motivo_lineas()   # T0141 (este action_send reemplaza al de requisition_residents)
            correos = rec._correos_grupo(GRUPO_COSTOS)
            template = self.env.ref('requisition_residents.mail_tmpl_requisition_materials_solicitud', raise_if_not_found=False)
            try:
                if template and correos:
                    # Aviso automático: se arma con permisos de sistema (el residente puede no tener lectura de la obra en el correo)
                    template.sudo().send_mail(rec.id, force_send=True, email_values={'model': 'requisition_materials', 'email_to': ', '.join(correos)})
                    rec._post_html(_('Se envió correo a Costos: ') + ', '.join(correos))
            except Exception:
                rec._post_html(_('Error al enviar el correo'))
            rec.state = 'in_approval'

    def _exigir_costos(self):
        if not (self.env.user.has_group(GRUPO_COSTOS) or self.env.user.has_group('base.group_system')):
            raise UserError(_('Solo Costos puede autorizar o rechazar requisiciones.'))

    def action_autorizar(self):
        # En Autorización -> Autorizado (por Costos) -> Enviado a Compras (automático). Las reglas automatizadas de la
        # especificación se ejecutan al guardar cada estado (Regla 3 al pasar a Autorizado).
        self._exigir_costos()
        for rec in self:
            if rec.state != 'in_approval':
                raise UserError(_('Solo se autorizan requisiciones En Autorización.'))
            rec.state = 'approved'
            rec.state = 'sent_purchase'
            rec._post_html(_('Autorizada por Costos y enviada a Compras para su consolidación.'))

    def action_rechazar(self):
        self._exigir_costos()
        for rec in self:
            if rec.state != 'in_approval':
                raise UserError(_('Solo se rechazan requisiciones En Autorización.'))
            rec.state = 'draft'
            rec._post_html(_('Rechazada por Costos: regresa a Borrador para su corrección.'))

    def action_confirm(self):
        # El proceso anterior generaba cotizaciones al aprobar; ahora Compras las genera al consolidar
        return self.action_autorizar()

    def action_regresar_borrador(self):
        for rec in self:
            consolidadas = rec.line_ids.mapped('compra_line_ids.order_id')
            if consolidadas:
                raise UserError(_('No se puede regresar a Borrador: Compras ya consolidó sus insumos en %s.')
                                % ', '.join(consolidadas.mapped('name')))
        return super().action_regresar_borrador()


class RequisitionMaterialsLine(models.Model):
    _inherit = 'requisition.materials.line'

    @api.depends('proyecto_global_id')
    def _compute_domain_obra(self):
        lista = []
        for record in self:
            if record.proyecto_global_id:
                for rec in record.proyecto_global_id.block_id.project_ids:
                    lista.append(rec.id)
            else:
                for rec in record.req_id.project_id:
                    lista.append(rec.id)

            record.obra_domain = json.dumps([('id', 'in', lista)])

    @api.depends('obra_id', 'tipo_requerimiento')
    def _compute_domain_product(self):
        lista = []
        for record in self:
            if record.obra_id and record.tipo_requerimiento == 'ordinario':
                self.env.cr.execute('''SELECT pp2.id 
                    FROM project_project pp JOIN gestion_obra_presupuesto gop ON pp.ID = gop.obra_id 
                        JOIN gestion_obra_partida gop2 ON gop.id = gop2.presupuesto_id 
                        JOIN product_product pp2 ON gop2.product_id = pp2.id 
                        JOIN product_template pt ON pp2.product_tmpl_id = pt.id and pt.purchase_ok = true and pt.active
                    WHERE pp.ID = ''' + str(record.obra_id.id) + ' GROUP BY 1 ORDER BY 1')
            else:
                self.env.cr.execute('''SELECT pp2.id 
                    FROM product_product pp2 JOIN product_template pt ON pp2.product_tmpl_id = pt.id and pt.purchase_ok = true and pt.active''')

            productos = self.env.cr.dictfetchall()
            for x in productos:
                lista.append(x['id'])                

            record.product_domain = json.dumps([('id', 'in', lista)])


    proyecto_global_id = fields.Many2one(related='req_id.proyecto_global_id', string='Proyecto Global', store=True)
    obra_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_obra)
    product_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_product)
    obra_id = fields.Many2one('project.project', string='Obra / Contrato', store=True)
    state = fields.Selection(related='req_id.state', string='Estatus', store=True)
    frente_id = fields.Many2one(related='obra_id.account_id', string='Analítica', 
        help='Define el frente de obra o contrato específico al que se imputa la recepción y el costo del insumo.')
    tipo_requerimiento = fields.Selection(TIPOS_REQUERIMIENTO, string='Tipo de Requerimiento', default='ordinario', required=True,
        help='Clasifica si la solicitud corresponde a insumos previstos en el catálogo base o a una aditiva/extra.')
    # T0141: etiqueta distinta del Motivo obligatorio de cada insumo (T0137) para que no haya dos columnas "Motivo"
    motivo_tipo = fields.Selection(MOTIVOS, string='Tipo de motivo extraordinario')
    motivo_extraordinario = fields.Text(string='Motivo Extraordinario',
        help='Justificación técnica de la necesidad extraordinaria (mínimo 15 caracteres).')
    compra_line_ids = fields.Many2many('purchase.order.line', 'requisicion_materiales_compra_rel', 'requisicion_line_id', 'compra_line_id',
        string='Líneas de compra', copy=False)
    atendida_anterior = fields.Boolean(string='Atendida por el proceso anterior', copy=False)
    pendiente_cotizar = fields.Boolean(string='Pendiente de cotizar', compute='_compute_pendiente_cotizar', store=True)

    

    @api.depends('state', 'compra_line_ids', 'atendida_anterior')
    def _compute_pendiente_cotizar(self):
        for line in self:
            line.pendiente_cotizar = line.state == 'sent_purchase' and not line.compra_line_ids and not line.atendida_anterior

    @api.onchange('motivo_tipo')
    def _onchange_motivo_tipo(self):
        if self.motivo_tipo and self.motivo_tipo != 'otro':
            self.motivo_extraordinario = dict(MOTIVOS)[self.motivo_tipo]
        elif self.motivo_tipo == 'otro' and self.motivo_extraordinario in dict(MOTIVOS).values():
            self.motivo_extraordinario = False

    @api.onchange('tipo_requerimiento')
    def _onchange_tipo_requerimiento(self):
        if self.tipo_requerimiento != 'extraordinario':
            self.motivo_tipo = False
            self.motivo_extraordinario = False

    @api.model
    def _motivo_desde_lista(self, vals):
        # El motivo de la lista se guarda como texto en motivo_extraordinario (el campo del catálogo); "Otro" usa lo que escribió
        if vals.get('motivo_tipo') and vals['motivo_tipo'] != 'otro':
            vals['motivo_extraordinario'] = dict(MOTIVOS)[vals['motivo_tipo']]
        return vals

    # Lo que captura el residente: una vez enviada la requisición ya no cambia (lo autorizado por Costos es lo que se consolida y compra).
    CAMPOS_CAPTURA = {'product_id', 'product_qty', 'product_uom_id', 'frente_id', 'tipo_requerimiento', 'motivo_tipo', 'motivo_extraordinario'}

    def _validar_captura_abierta(self, requisiciones):
        if self.env.su:
            return
        cerradas = requisiciones.filtered(lambda r: r.state != 'draft')
        if cerradas:
            raise UserError(_('La requisición %s ya fue enviada: sus insumos no se pueden agregar, quitar ni modificar. '
                              'Si hay que corregirla, debe regresarse a Borrador.') % ', '.join(cerradas.mapped('name')))

    @api.model_create_multi
    def create(self, vals_list):
        self._validar_captura_abierta(self.env['requisition.materials'].browse([v['req_id'] for v in vals_list if v.get('req_id')]))
        return super().create([self._motivo_desde_lista(dict(v)) for v in vals_list])

    def write(self, vals):
        if self.CAMPOS_CAPTURA & set(vals):
            self._validar_captura_abierta(self.mapped('req_id'))
        return super().write(self._motivo_desde_lista(dict(vals)))

    def unlink(self):
        self._validar_captura_abierta(self.mapped('req_id'))
        return super().unlink()

    def action_crear_rfq(self):
        return {'type': 'ir.actions.act_window', 'name': _('Crear Solicitud de Cotización (RFQ)'), 'res_model': 'crear.rfq.consolidada.wizard',
                'view_mode': 'form', 'target': 'new', 'context': {'default_linea_ids': [(6, 0, self.ids)]}}
