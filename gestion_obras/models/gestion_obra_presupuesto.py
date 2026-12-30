# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import json
from .seguridad import NIVEL_1, NIVEL_2, NIVEL_4, exigir_nivel
import logging

_logger = logging.getLogger(__name__)

PARTIDA_EXTRAORDINARIOS = 'EXTRAORDINARIOS'
CAMPOS_BASE_PARTIDA = {'presupuesto_id', 'name', 'es_extraordinario', 'product_id', 'cantidad_base', 'precio_unitario_base'}


class GestionObraPresupuesto(models.Model):
    _name = 'gestion.obra.presupuesto'
    _description = 'Presupuesto Control de Obra'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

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


    name = fields.Char(string='Nombre Presupuesto', required=True, tracking=True)
    block_id = fields.Many2one('project.blocks', string='Bloque')
    obra_id = fields.Many2one('project.project', string='Obra / Proyecto', tracking=True)
    obra_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_obra)
    base_id = fields.Many2one('gestion.obra.presupuesto.base', string='Prespuesto Base', compute='_compute_presupuestos', store=True)
    preoperativo_id = fields.Many2one('gestion.obra.presupuesto.preoperativo', string='Presupuesto Preoperativo', compute='_compute_presupuestos', store=True)
    analytic_id = fields.Many2one('account.analytic.account', string='Analitica', required=True, tracking=True, compute='_compute_presupuestos', store=True)
    company_id = fields.Many2one('res.company', string='Empresa', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Moneda')
    # T0120: N4 captura y envía a revisión; N2 aprueba en lo operativo; N1 aprueba en definitiva y congela la base
    state = fields.Selection([('draft', 'Borrador'), ('in_revision', 'En Revisión Técnica'), ('op_approved', 'Aprobación Operativa'),
        ('approved', 'Base Aprobada (Congelada)')], string='Estatus', default='draft', required=True, tracking=True)
    fecha_congelamiento = fields.Datetime(string='Fecha de congelamiento', readonly=True, copy=False)
    partida_ids = fields.One2many('gestion.obra.partida', 'presupuesto_id', string='Partidas')
    tipo_ids = fields.One2many('gestion.obra.kontrol.insumo', 'presupuesto_id', string='Insumos')
    modificacion_ids = fields.One2many('gestion.obra.modificacion', 'presupuesto_id', string='Órdenes de Cambio / Aditivas')
    modificacion_count = fields.Integer(string='Modificaciones', compute='_compute_modificacion_count')
    monto_base_original = fields.Monetary(string='Presupuesto Base (Original)', compute='_compute_totales', store=True,
        help='Suma de las partidas del presupuesto base. Se congela al aprobar la base: solo cambia por medio de modificaciones.')
    monto_aditivas_acum = fields.Monetary(string='Aditivas Acumuladas', compute='_compute_totales', store=True)
    monto_deductivas_acum = fields.Monetary(string='Deductivas Acumuladas', compute='_compute_totales', store=True)
    monto_presupuesto_control = fields.Monetary(string='Presupuesto Control', compute='_compute_totales', store=True)
    monto_comprometido_oc = fields.Monetary(string='Monto Comprometido en Compras', compute='_compute_comprometido',
        help='Órdenes de compra confirmadas con distribución analítica a la obra, más contratos activos o finiquitados de la obra.')
    saldo_disponible_compras = fields.Monetary(string='Saldo Disponible Compras', compute='_compute_comprometido')

    _sql_constraints = [('obra_uniq', 'unique(obra_id)', 'Ya existe un presupuesto para esta obra.')]

    @api.onchange('obra_id')
    def _compute_presupuestos(self):
        for rec in self:
            if rec.obra_id:
                lead = rec.obra_id.lead_id
                rec.base_id = lead.base_ids.filtered(lambda m: m.state == 'win')
                rec.preoperativo_id = self.env['gestion.obra.presupuesto.preoperativo'].search([('lead_id', '=', lead.id)])
                rec.analytic_id = lead.analytic_id or rec.obra_id.account_id

    @api.depends('partida_ids.monto_total_partida', 'partida_ids.es_extraordinario', 'modificacion_ids.state', 'modificacion_ids.tipo_movimiento', 
        'modificacion_ids.monto_total_afectacion')
    def _compute_totales(self):
        for rec in self:
            aplicadas = rec.modificacion_ids.filtered(lambda m: m.state == 'approved')
            aditivas = sum(aplicadas.filtered(lambda m: m.tipo_movimiento in ('aditiva', 'extraordinario')).mapped('monto_total_afectacion'))
            deductivas = sum(aplicadas.filtered(lambda m: m.tipo_movimiento == 'deductiva').mapped('monto_total_afectacion'))
            rec.monto_aditivas_acum = aditivas
            rec.monto_deductivas_acum = deductivas * -1            
            rec.monto_presupuesto_control = sum(rec.tipo_ids.mapped('total')) + sum(aplicadas.filtered(lambda m: m.tipo_movimiento in ['deductiva', 'aditiva']).mapped('monto_total_afectacion'))

    def _compute_comprometido(self):
        for rec in self:
            total = 0.0
            # Compras confirmadas de la obra
            ordenes = self.env['purchase.order'].sudo().search([('project_id', '=', rec.obra_id.id), ('state', 'in', ('purchase', 'done'))])
            for orden in ordenes:
                for linea in orden.order_line:
                    if linea.display_type:
                        continue

                    subtotal = linea.price_subtotal
                    if linea.currency_id != rec.currency_id:
                        subtotal = linea.currency_id._convert(subtotal, rec.currency_id, rec.company_id, orden.date_order or fields.Date.today())

                    total += subtotal

            # Contratos activos o finiquitados
            # T0152: el contrato se liga por su obra (project_id); su obra_id es la cuenta analítica y nunca coincidía con el proyecto
            contratos = self.env['gestion.obra.contrato'].sudo().search([('project_id', '=', rec.obra_id.id), ('state', 'in', ('active', 'done'))])
            total += sum(contratos.mapped('monto_contratado'))
            rec.monto_comprometido_oc = total
            rec.saldo_disponible_compras = (rec.monto_presupuesto_control - total)


    def _compute_modificacion_count(self):
        for rec in self:
            rec.modificacion_count = len(rec.modificacion_ids)

    # Nivel que exige cada estado destino: ni desde el kanban ni por código se salta la matriz de autorizaciones
    NIVEL_POR_ESTADO = {'in_revision': (NIVEL_4, 'enviar el presupuesto a revisión técnica'), 'op_approved': (NIVEL_2, 'dar la aprobación operativa del presupuesto'),
                        'approved': (NIVEL_1, 'aprobar y congelar el presupuesto base'), 'draft': (NIVEL_2, 'regresar el presupuesto a Borrador')}

    def write(self, vals):
        if {'obra_id', 'company_id'} & set(vals) and any(rec.state == 'approved' for rec in self):
            raise UserError(_('La obra de un presupuesto con la base congelada no se puede cambiar.'))
        if vals.get('state') in self.NIVEL_POR_ESTADO and any(rec.state != vals['state'] for rec in self):
            exigir_nivel(self.env, *self.NIVEL_POR_ESTADO[vals['state']])
        return super().write(vals)

    def unlink(self):
        if any(rec.state == 'approved' for rec in self):
            raise UserError(_('Un presupuesto con la base congelada no se puede eliminar.'))
        return super().unlink()

    def action_enviar_revision(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Solo se envía a revisión técnica un presupuesto en Borrador.'))
            if not rec.partida_ids.filtered(lambda p: not p.es_extraordinario):
                raise UserError(_('Capture al menos una partida antes de enviar el presupuesto a revisión.'))
            rec.state = 'in_revision'

    def action_aprobar_operativo(self):
        for rec in self:
            if rec.state != 'in_revision':
                raise UserError(_('Solo se aprueba en lo operativo un presupuesto En Revisión Técnica.'))
            rec.state = 'op_approved'

    def action_aprobar_base(self):
        for rec in self:
            if rec.state != 'op_approved':
                raise UserError(_('El presupuesto necesita la Aprobación Operativa (Nivel 2) antes de la aprobación definitiva.'))
            if not rec.partida_ids.filtered(lambda p: not p.es_extraordinario):
                raise UserError(_('Capture al menos una partida antes de aprobar el presupuesto base.'))
            rec.write({'state': 'approved', 'fecha_congelamiento': fields.Datetime.now()})

    def action_regresar_borrador(self):
        for rec in self:
            if rec.state not in ('in_revision', 'op_approved'):
                raise UserError(_('Solo regresa a Borrador un presupuesto En Revisión o con Aprobación Operativa; la base congelada solo cambia con modificaciones.'))
            rec.state = 'draft'

    def action_ver_modificaciones(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Modificaciones'), 'res_model': 'gestion.obra.modificacion',
                'view_mode': 'list,form', 'domain': [('presupuesto_id', '=', self.id)], 'context': {'default_presupuesto_id': self.id}}


class GestionObraPartida(models.Model):
    _name = 'gestion.obra.partida'
    _description = 'Partida Presupuestal e Insumos'
    _rec_name = 'budget_id'
    _order = 'presupuesto_id, sequence, id'

    @api.depends('presupuesto_id')
    def _compute_domain_budget(self):
        lista = []
        for record in self:
            if record.presupuesto_id.base_id:
                for rec in record.presupuesto_id.base_id.filtered(lambda u: u.state == 'win'):
                    base = rec

                if base:
                    self.env.cr.execute('SELECT budget_id FROM gestion_obra_presupuesto_base_line WHERE base_id = ' + str(base.id) + ' GROUP BY 1')
                    lineas = self.env.cr.dictfetchall()
                    for x in lineas:
                        lista.append(x['budget_id'])
            record.budget_domain = json.dumps([('id', 'in', lista)])

    presupuesto_id = fields.Many2one('gestion.obra.presupuesto', string='Presupuesto', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Secuencia', default=10)
    budget_id = fields.Many2one(comodel_name='product.budget.item', string='Partida')
    budget_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_budget)
    es_extraordinario = fields.Boolean(string='Es Partida Extraordinario', default=False)
    concept_id = fields.Many2one('product.template', string='Concepto', domain="[('sale_ok','=','True')]")
    product_id = fields.Many2one('product.product', string='Insumo', domain="[('purchase_ok','=','True')]")
    default_code = fields.Char(related='product_id.default_code', string='Ref. Interna')
    currency_id = fields.Many2one(related='presupuesto_id.currency_id', string='Moneda')
    cantidad_base = fields.Float(string='Cantidad Base', digits='Product Unit of Measure')
    cantidad_concepto = fields.Float(string='Cantidad Concepto', digits='Product Unit of Measure')
    precio_unitario_base = fields.Monetary(string='P.U. Base')
    monto_total_partida = fields.Monetary(string='Monto Base', compute='_compute_monto', store=True)
    indirecto = fields.Float(string='% Costos Indirectos')
    financiamiento = fields.Float(string='% Costos de Financiamiento')
    utilidad = fields.Float(string='% Utilidad')
    adicionales = fields.Float(string='% Cargos adicionales')
    basico = fields.Char(string='Básico')

    @api.depends('cantidad_base', 'precio_unitario_base')
    def _compute_monto(self):
        for line in self:
            line.monto_total_partida = line.cantidad_base * line.precio_unitario_base

    @api.constrains('cantidad_base', 'precio_unitario_base')
    def _check_base(self):
        for line in self:
            if line.cantidad_base < 0 or line.precio_unitario_base < 0:
                raise ValidationError(_('La cantidad y el precio unitario base no pueden ser negativos (partida %s).', line.display_name))

    @api.depends('budget_id', 'concept_id', 'product_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' / '.join(r.display_name for r in (rec.budget_id, rec.concept_id, rec.product_id) if r) or _('Partida')

    def _congelada(self):
        return not self.env.context.get('gestion_obras_sistema') and any(p.presupuesto_id.state == 'approved' for p in self)

    @api.model_create_multi
    def create(self, vals_list):
        partidas = super().create(vals_list)
        if partidas._congelada():
            raise UserError(_('El presupuesto base está congelado. Para agregar conceptos registre una Aditiva o un Extraordinario.'))
        return partidas

    def write(self, vals):
        if CAMPOS_BASE_PARTIDA & set(vals) and self._congelada():
            raise UserError(_('El presupuesto base está congelado: ninguna partida se puede editar. Registre una Aditiva, Deductiva u Orden de Cambio.'))
        return super().write(vals)

    def unlink(self):
        if any(p.presupuesto_id.state == 'approved' for p in self):
            raise UserError(_('El presupuesto base está congelado: ninguna partida se puede eliminar. Registre una Aditiva, Deductiva u Concepto extraordinario.'))
        return super().unlink()


class GestionObraTipoInsumo(models.Model):
    _name = 'gestion.obra.kontrol.insumo'
    _description = 'Presupuesto por insumo'
    _rec_name = 'tipo_insumo_id'

    presupuesto_id = fields.Many2one('gestion.obra.presupuesto', string='Presupuesto', required=True, ondelete='cascade')
    tipo_insumo_id = fields.Many2one('product.tipo.insumo', string='Tipo de Gasto')
    importe = fields.Float(string='Importe')
    indirecto = fields.Float(string='Costos Indirectos')
    financiamiento = fields.Float(string='Costos de Financiamiento')
    utilidad = fields.Float(string='Utilidad')
    adicionales = fields.Float(string='Cargos adicionales')
    total = fields.Float(string='Total', compute='_compute_importe', store=True)
    modificacion_ids = fields.One2many('gestion.obra.modificacion.linea', 'tipo_id', string='Movimientos')
    monto_modificaciones = fields.Float(string='Modificaciones', 
        help='Efecto neto de las aditivas, deductivas, extraordinarios y traspasos autorizados sobre la partida.')
    monto_control = fields.Float(string='Monto Control', compute='_compute_control')
    monto_comprometido_oc = fields.Float(string='Compras Comprometidas', compute='_compute_comprometido_oc')

    _sql_constraints = [('presupuesto_tipo_insumo_uniq', 'unique(presupuesto_id, tipo_insumo_id)', 
        'No puede existir más de un registro del mismo tipo de insumo en un presupuesto.')]

    @api.depends('importe', 'indirecto', 'financiamiento', 'utilidad', 'adicionales')
    def _compute_importe(self):
        for rec in self:
            rec.total = rec.importe + rec.indirecto + rec.financiamiento + rec.utilidad + rec.adicionales

    def _compute_comprometido_oc(self):
        PurchaseLine = self.env['purchase.order.line'].sudo()
        for rec in self:
            comprometido = 0.0
            lineas = PurchaseLine.search([('order_id.project_id', '=', rec.presupuesto_id.obra_id.id), ('order_id.state', 'in', ('purchase', 'done')),
                ('tipo_insumo_id', '=', rec.tipo_insumo_id.id), ('display_type', '=', False)])
            for linea in lineas:
                importe = linea.price_subtotal
                comprometido += importe

            rec.monto_comprometido_oc = comprometido


    @api.depends('total', 'monto_modificaciones', 'presupuesto_id.obra_id')
    def _compute_control(self):
        PurchaseLine = self.env['purchase.order.line'].sudo()
        for rec in self:
            # Presupuesto autorizado antes de compras
            presupuesto_autorizado = (rec.total + rec.monto_modificaciones)
            # Compras confirmadas de la obra y tipo de insumo
            lineas = PurchaseLine.search([('order_id.project_id', '=', rec.presupuesto_id.obra_id.id), ('order_id.state', 'in', ('purchase', 'done')),
                ('tipo_insumo_id', '=', rec.tipo_insumo_id.id), ('display_type', '=', False),])
            comprometido = 0.0
            for linea in lineas:
                importe = linea.price_subtotal
                comprometido += importe

            rec.monto_comprometido_oc = comprometido
            # Saldo disponible actualizado
            rec.monto_control = presupuesto_autorizado - comprometido
