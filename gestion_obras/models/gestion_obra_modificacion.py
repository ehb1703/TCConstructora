# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import json
from .seguridad import NIVEL_1, NIVEL_2, NIVEL_4, exigir_nivel
import logging

_logger = logging.getLogger(__name__)

# T0120: N4 registra y hace la revisión técnica; N2 da la aprobación final; los extraordinarios (variaciones críticas) solo N1
GRUPO_TECNICO = NIVEL_4
GRUPO_DIRECCION = NIVEL_2


class GestionObraModificacion(models.Model):
    _name = 'gestion.obra.modificacion'
    _description = 'Aditivas, Deductivas y Órdenes de Cambio'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(string='Folio Cambio', required=True, readonly=True, copy=False, default=lambda self: _('Nuevo'))
    presupuesto_id = fields.Many2one('gestion.obra.presupuesto', string='Presupuesto Control', required=True, tracking=True,
        domain="[('state', '=', 'approved')]")
    obra_id = fields.Many2one(related='presupuesto_id.obra_id', string='Obra', store=True)
    currency_id = fields.Many2one(related='presupuesto_id.currency_id', string='Moneda')
    tipo_movimiento = fields.Selection([('aditiva', 'Aditiva'), ('deductiva', 'Deductiva'), ('transferencia', 'Transferencia'), 
        ('extraordinario', 'Concepto Extraordinario')], string='Orden de Cambio', required=True, tracking=True)
    linea_ids = fields.One2many('gestion.obra.modificacion.linea', 'modificacion_id', string='Desglose', copy=True)
    monto_total_afectacion = fields.Float(string='Impacto Financiero Total ($)', 
        help='Aditivas, deductivas y extraordinarios: suma del desglose. Traspasos: monto reasignado (el total global no cambia).')
    ampliacion_plazo_dias = fields.Integer(string='Ampliación de Plazo (Días)', tracking=True)
    justificacion = fields.Text(string='Memoria Descriptiva / Justificación Técnica', required=True)
    folio_bitacora = fields.Char(string='Folio Bitácora de Obra', tracking=True)
    state = fields.Selection([('draft', 'Borrador'), ('pending_tech', 'Aprobación Técnica'), ('pending_dir', 'Aprobación Dirección'),
        ('approved', 'Autorizado / Aplicado'), ('rejected', 'Rechazado')], string='Estatus', default='draft', required=True, tracking=True, copy=False)
    aprobo_tecnico_id = fields.Many2one('res.users', string='Aprobó (técnica)', readonly=True, copy=False)
    aprobo_direccion_id = fields.Many2one('res.users', string='Aprobó (dirección)', readonly=True, copy=False)

    def _actualizar_monto_total(self):
        for rec in self:
            monto_total_afectacion = sum(rec.linea_ids.mapped('monto_efecto'))
            if rec.tipo_movimiento == 'transferencia':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento in ('extraordinaro'))) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Transferencia.'))
                if monto_total_afectacion != 0.0:
                    raise UserError(_('El monto afectado en una transferencia debe de ser 0.'))

            if rec.tipo_movimiento == 'aditiva':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento != 'aditiva')) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Aditiva.'))

            if rec.tipo_movimiento == 'deductiva':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento != 'deductiva')) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Deductiva.'))

            rec.monto_total_afectacion = monto_total_afectacion


    @api.constrains('ampliacion_plazo_dias')
    def _check_plazo(self):
        for rec in self:
            if rec.ampliacion_plazo_dias < 0:
                raise ValidationError(_('La ampliación de plazo no puede ser negativa.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('Nuevo')) == _('Nuevo'):
                vals['name'] = self.env['ir.sequence'].next_by_code('gestion.obra.modificacion') or _('Nuevo')
        records = super().create(vals_list)
        records._actualizar_monto_total()
        return records

    def write(self, vals):
        if not self.env.su:
            if vals.get('state') == 'pending_tech':
                exigir_nivel(self.env, NIVEL_4, 'enviar la modificación a revisión técnica')
            if vals.get('state') == 'pending_dir':
                exigir_nivel(self.env, GRUPO_TECNICO, 'dar la aprobación técnica')
            if vals.get('state') == 'approved':
                exigir_nivel(self.env, GRUPO_DIRECCION, 'dar la aprobación final')
                if any(rec.tipo_movimiento == 'extraordinario' for rec in self):
                    exigir_nivel(self.env, NIVEL_1, 'aprobar un extraordinario (variación crítica)')
            cerradas = self.filtered(lambda m: m.state in ('approved', 'rejected'))
            if cerradas and set(vals) - {'state', 'message_main_attachment_id'} and not self.env.context.get('gestion_obras_sistema'):
                raise UserError(_('Una modificación autorizada o rechazada no se puede editar.'))
        
        res = super().write(vals)
        if 'linea_ids' in vals:
            self._actualizar_monto_total()

        return res


    def unlink(self):
        if any(rec.state not in ('draft', 'rejected') for rec in self):
            raise UserError(_('Solo se pueden eliminar modificaciones en Borrador o Rechazadas.'))
        return super().unlink()

    def _validar_desglose(self):
        #Reglas del tipo de movimiento. Se revisan al enviar y otra vez al autorizar.
        self.ensure_one()
        if self.presupuesto_id.state != 'approved':
            raise UserError(_('El presupuesto %s no tiene la base aprobada; las modificaciones solo aplican sobre la base congelada.', self.presupuesto_id.name))
        if not self.linea_ids:
            raise UserError(_('Capture el desglose de la modificación.'))
        
        moneda = self.currency_id
        if self.tipo_movimiento == 'extraordinario':
            for linea in self.linea_ids:
                if not linea.product_id or not linea.product_id.default_code:
                    raise UserError(_('Un extraordinario requiere el desglose por insumo con referencia interna (línea: %s).', linea.descripcion or '-'))
        
        if self.tipo_movimiento in ('deductiva', 'orden_cambio'):
            for partida in self.linea_ids.partida_id:
                efecto = sum(self.linea_ids.filtered(lambda l: l.partida_id == partida).mapped('monto_efecto'))
                if moneda.compare_amounts(partida.monto_control + efecto, 0) < 0:
                    raise UserError(_('La partida %(p)s quedaría con saldo negativo (control %(c)s, movimiento %(m)s).',
                                      p=partida.name, c=partida.monto_control, m=efecto))


    def action_enviar(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Solo se envía a aprobación una modificación en Borrador.'))
            rec._validar_desglose()
            rec.state = 'pending_tech'

    def action_aprobar_tecnico(self):
        for rec in self:
            if rec.state != 'pending_tech':
                raise UserError(_('La modificación no está en Aprobación Técnica.'))
            rec.write({'state': 'pending_dir', 'aprobo_tecnico_id': self.env.user.id})

    def action_aprobar_direccion(self):
        for rec in self:
            if rec.state != 'pending_dir':
                raise UserError(_('La modificación no está en Aprobación de Dirección.'))
            rec._validar_desglose()
            if rec.tipo_movimiento == 'extraordinario':
                partida = rec.presupuesto_id._partida_extraordinarios()
                rec.linea_ids.with_context(gestion_obras_sistema=True).write({'partida_id': partida.id})
            else:
                rec.presupuesto_id.calcula_insumos()
            rec.write({'state': 'approved', 'aprobo_direccion_id': self.env.user.id})

    def action_rechazar(self):
        for rec in self:
            if rec.state not in ('pending_tech', 'pending_dir'):
                raise UserError(_('Solo se rechaza una modificación en aprobación.'))
            grupo = GRUPO_TECNICO if rec.state == 'pending_tech' else GRUPO_DIRECCION
            if not self.env.su and not self.env.user.has_group(grupo):
                raise UserError(_('No tiene permiso para rechazar esta modificación en su etapa actual.'))
            rec.state = 'rejected'

    def action_borrador(self):
        for rec in self:
            if rec.state != 'rejected':
                raise UserError(_('Solo una modificación rechazada regresa a Borrador.'))
            rec.with_context(gestion_obras_sistema=True).write({'state': 'draft', 'aprobo_tecnico_id': False, 'aprobo_direccion_id': False})


class GestionObraModificacionLinea(models.Model):
    _name = 'gestion.obra.modificacion.linea'
    _description = 'Desglose de modificación presupuestal'

    @api.depends('presupuesto_id', 'tipo_movimiento')
    def _compute_domain_type(self):
        lista = []
        for record in self:
            if not record.tipo_movimiento:
                tipo_movimiento = record.modificacion_id.tipo_movimiento
            else:
                tipo_movimiento = record.tipo_movimiento
            
            if tipo_movimiento not in ('extraordinario'):
                record.env.cr.execute('SELECT tipo_insumo_id FROM gestion_obra_kontrol_insumo goki WHERE presupuesto_id = ' + str(record.presupuesto_id.id) 
                    + ' GROUP BY 1')
                lineas = record.env.cr.dictfetchall()
                for x in lineas:
                    lista.append(x['tipo_insumo_id'])
            record.tipo_domain = json.dumps([('id', 'in', lista)])

    modificacion_id = fields.Many2one('gestion.obra.modificacion', string='Modificación', required=True, ondelete='cascade')
    presupuesto_id = fields.Many2one(related='modificacion_id.presupuesto_id', string='Presupuesto')
    tipo_movimiento = fields.Selection([('aditiva', 'Aditiva'), ('deductiva', 'Deductiva'), ('extraordinario', 'Concepto Extraordinario')], 
        string='Orden de Cambio', required=True, tracking=True, default='')
    currency_id = fields.Many2one(related='modificacion_id.currency_id', string='Moneda')
    partida_id = fields.Many2one('gestion.obra.partida', string='Partida', ondelete='restrict', domain="[('presupuesto_id', '=', presupuesto_id)]")
    tipo_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_type)
    tipo_id = fields.Many2one(comodel_name='product.tipo.insumo', string='Origen')
    importe = fields.Float(string='Importe')
    monto_efecto = fields.Float(string='Efecto en la partida')
    product_id = fields.Many2one('product.product', string='Insumo')
    descripcion = fields.Char(string='Descripción')
    cantidad = fields.Float(string='Cantidad', digits='Product Unit of Measure',
        help='Volumen que se agrega o reduce. En traspasos, negativa en la partida que cede saldo.')
    precio_unitario = fields.Monetary(string='P.U.', help='Para un ajuste de precio: cantidad afectada por la diferencia de precio unitario.')
    monto = fields.Float(string='Importe', compute='_compute_monto', store=True)

    _sql_constraints = [('unique_tipo_modificacion', 'UNIQUE(modificacion_id, tipo_id)', 
        'No puedes registrar dos veces el mismo tipo de insumo en una modificación.'),]

    @api.depends('cantidad', 'precio_unitario', 'modificacion_id.tipo_movimiento', 'tipo_id', 'importe')
    def _compute_monto(self):
        for line in self:
            if line.tipo_movimiento == 'extraordinario':
                line.monto = line.cantidad * line.precio_unitario
                line.monto_efecto = -line.monto if line.tipo_movimiento == 'deductiva' else line.monto

    @api.onchange('tipo_movimiento', 'tipo_id', 'importe')
    def onchange_datos(self):
        if self.tipo_movimiento and self.tipo_id and self.importe:
            if self.tipo_movimiento == 'aditiva':
                self.monto_efecto = self.importe
            if self.tipo_movimiento == 'deductiva':
                insumo = self.env['gestion.obra.kontrol.insumo'].search([('presupuesto_id', '=', self.presupuesto_id.id), 
                    ('tipo_insumo_id', '=', self.tipo_id.id)])
                if insumo.monto_control < self.importe:
                    raise UserError(_('El importe a reducir es mayor que el saldo del presupuesto. Favor de verificar antes de realizar el movimiento.'))
                self.monto_efecto = self.importe * -1

    def _bloqueada(self):
        return not self.env.context.get('gestion_obras_sistema') and any(l.modificacion_id.state != 'draft' for l in self)

    @api.model_create_multi
    def create(self, vals_list):
        lineas = super().create(vals_list)
        if lineas._bloqueada():
            raise UserError(_('El desglose solo se captura con la modificación en Borrador.'))
        return lineas

    def write(self, vals):
        if self._bloqueada():
            raise UserError(_('El desglose solo se edita con la modificación en Borrador.'))
        return super().write(vals)

    def unlink(self):
        if self._bloqueada():
            raise UserError(_('El desglose solo se edita con la modificación en Borrador.'))
        return super().unlink()
