# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import json
from .seguridad import NIVEL_1, NIVEL_2, NIVEL_4, exigir_nivel
import logging

_logger = logging.getLogger(__name__)

GRUPO_PU = 'gestion_obras.group_precios_unitarios'   # T0142: Precios Unitarios (APU)
# T0142 paso 6: datos de la regularización contractual que se pueden seguir capturando con la modificación ya autorizada
CAMPOS_CONTRACTUALES = {'tipo_obra_contrato', 'folio_contractual', 'estado_contractual', 'fecha_contractual'}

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
    # ---- T0142: solicitudes extraordinarias y aditivas que nacen de una compra ----
    compra_ids = fields.One2many('purchase.order', 'modificacion_id', string='Órdenes de compra')
    compra_count = fields.Integer(string='Compras', compute='_compute_compra_count')
    numero_revision = fields.Integer(string='REV', readonly=True, copy=False,
        help='Número de revisión del Presupuesto Control: se asigna al autorizar (REV 1, REV 2, ...) y queda en el historial.')
    motivo_rechazo = fields.Text(string='Motivo de rechazo', tracking=True, copy=False)
    apu_ids = fields.One2many('gestion.obra.modificacion.apu', 'modificacion_id', string='Análisis de Precio Unitario', copy=True)
    apu_responsable_id = fields.Many2one('res.users', string='APU registrado por', readonly=True, copy=False, tracking=True)
    apu_fecha = fields.Datetime(string='Fecha del APU', readonly=True, copy=False, tracking=True)
    observaciones_apu = fields.Text(string='Observaciones técnicas (APU)', tracking=True)
    tipo_obra_contrato = fields.Selection([('publica', 'Obra pública'), ('privada', 'Obra privada')], string='Tipo de obra',
        compute='_compute_tipo_obra_contrato', store=True, readonly=False, tracking=True,
        help='Sale de la clasificación del cliente de la obra (Gubernamental = pública, Privado = privada); se captura si no la tiene.')
    documento_contractual = fields.Selection([('minuta', 'Minuta de Trabajo'), ('adendum', 'Convenio modificatorio / Adendum')],
        string='Documento contractual', compute='_compute_documento_contractual', store=True)
    folio_contractual = fields.Char(string='Folio de minuta / adendum', tracking=True, copy=False)
    estado_contractual = fields.Selection([('pendiente', 'Pendiente'), ('en_tramite', 'En trámite'), ('firmado', 'Firmado')],
        string='Estatus contractual', default='pendiente', tracking=True, copy=False)
    fecha_contractual = fields.Date(string='Fecha de firma', tracking=True, copy=False)

    def _compute_compra_count(self):
        for rec in self:
            # lectura con permisos de sistema: Control Presupuestal y Dirección no necesariamente tienen el grupo de Compras
            rec.compra_count = len(rec.sudo().compra_ids)

    @api.depends('obra_id.partner_id.commercial_partner_id.clasification')
    def _compute_tipo_obra_contrato(self):
        for rec in self:
            clase = rec.obra_id.partner_id.commercial_partner_id.clasification
            if clase in ('gob', 'priv'):
                rec.tipo_obra_contrato = 'publica' if clase == 'gob' else 'privada'
            elif not rec.tipo_obra_contrato:
                rec.tipo_obra_contrato = False

    @api.depends('tipo_obra_contrato')
    def _compute_documento_contractual(self):
        for rec in self:
            rec.documento_contractual = {'publica': 'minuta', 'privada': 'adendum'}.get(rec.tipo_obra_contrato, False)

    @api.constrains('estado_contractual', 'folio_contractual', 'tipo_obra_contrato')
    def _check_contractual(self):
        for rec in self:
            if rec.estado_contractual == 'firmado' and not (rec.tipo_obra_contrato and (rec.folio_contractual or '').strip()):
                raise ValidationError(_('Para marcar como Firmado indique si la obra es pública o privada y el folio de la %s.')
                                      % (dict(self._fields['documento_contractual'].selection).get(rec.documento_contractual) or _('minuta o adendum')))

    def _actualizar_monto_total(self):
        for rec in self:
            monto_total_afectacion = sum(rec.linea_ids.mapped('monto_efecto'))
            if rec.tipo_movimiento == 'transferencia':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento == 'extraordinario')) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Transferencia.'))
                if monto_total_afectacion != 0.0:
                    raise UserError(_('El monto afectado en una transferencia debe de ser 0.'))

            if rec.tipo_movimiento == 'aditiva':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento != 'aditiva')) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Aditiva.'))

            if rec.tipo_movimiento == 'deductiva':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento != 'deductiva')) != 0:
                    raise UserError(_('No es un movimiento adecuado para la Deductiva.'))

            if rec.tipo_movimiento == 'extraordinario':
                if len(self.linea_ids.filtered(lambda m: m.tipo_movimiento != 'extraordinario')) != 0:
                    raise UserError(_('No es un movimiento adecuado para un concepto extraordinario.'))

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
            # T0142: la regularización contractual (minuta / adendum) se documenta después de autorizar
            permitidos = {'state', 'message_main_attachment_id'} | (CAMPOS_CONTRACTUALES if all(m.state == 'approved' for m in cerradas) else set())
            if cerradas and set(vals) - permitidos and not self.env.context.get('gestion_obras_sistema'):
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
        
        if self.tipo_movimiento == 'deductiva':
            # El saldo vive en el Kontrol por tipo de insumo (la partida ya no tiene monto_control)
            Kontrol = self.env['gestion.obra.kontrol.insumo']
            for tipo in self.linea_ids.tipo_id:
                kontrol = Kontrol.search([('presupuesto_id', '=', self.presupuesto_id.id), ('tipo_insumo_id', '=', tipo.id)], limit=1)
                efecto = sum(self.linea_ids.filtered(lambda l: l.tipo_id == tipo).mapped('monto_efecto'))
                if moneda.compare_amounts(kontrol.monto_control + efecto, 0) < 0:
                    raise UserError(_('El tipo de insumo %(p)s quedaría con saldo negativo (control %(c)s, movimiento %(m)s).',
                                      p=tipo.display_name, c=kontrol.monto_control, m=efecto))

    def action_enviar(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Solo se envía a aprobación una modificación en Borrador.'))
            rec._validar_desglose()
            # T0142: una solicitud que nace de una compra no avanza sin el APU de Precios Unitarios
            if rec.sudo().compra_ids and not rec.apu_fecha:
                raise UserError(_('La solicitud %s viene de una compra: Precios Unitarios debe registrar el Análisis de Precio Unitario '
                                  '(botón "Registrar APU") antes de enviarla a aprobación.') % rec.name)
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
            presupuesto = rec.presupuesto_id
            primera = presupuesto.partida_ids[:1]   # antes 'partidas_ids' (no existe): toda aprobación final tronaba
            secuencia = max(presupuesto.partida_ids.mapped('sequence'),default=0) + 1
            if rec.tipo_movimiento == 'extraordinario':
                for linea in rec.linea_ids:
                    # Crear una partida por cada concepto
                    partida = self.env['gestion.obra.partida'].with_context(gestion_obras_sistema=True).create({'presupuesto_id': presupuesto.id,
                        'es_extraordinario': True, 'sequence': secuencia, 'product_id': linea.product_id.id,
                        'cantidad_base': linea.cantidad, 'precio_unitario_base': linea.precio_unitario, 'indirecto': primera.indirecto, 
                        'financiamiento': primera.financiamiento, 'utilidad': primera.utilidad, 'adicionales': primera.adicionales})
                    # Asociar la línea con su partida
                    linea.with_context(gestion_obras_sistema=True).write({'partida_id': partida.id})
                    secuencia += 1

                if rec.linea_ids:
                    rec.env.cr.execute('''SELECT pt.tipo_insumo_id, indirecto, financiamiento, utilidad, adicionales, 
                            SUM(cantidad_concepto * monto_total_partida) IMPORTE
                        FROM gestion_obra_partida gop JOIN product_product pp ON gop.PRODUCT_ID = pp.id JOIN product_template pt ON pp.product_tmpl_id = pt.id
                        WHERE gop.presupuesto_id = %s AND gop.es_extraordinario is True 
                        AND NOT EXISTS (SELECT * FROM gestion_obra_kontrol_insumo goki WHERE goki.presupuesto_id = gop.presupuesto_id 
                            AND pt.tipo_insumo_id = goki.tipo_insumo_id) GROUP BY 1, 2, 3, 4, 5''', (presupuesto.id,))
                    insumos = rec.env.cr.dictfetchall()
                    if insumos:
                        for x in insumos:
                            kontrol = self.env['gestion.obra.kontrol.insumo'].create({'presupuesto_id': presupuesto.id, 'tipo_insumo_id': x['tipo_insumo_id']})

            rev = max(rec.presupuesto_id.modificacion_ids.filtered(lambda m: m.state == 'approved').mapped('numero_revision') or [0]) + 1
            rec.write({'state': 'approved', 'aprobo_direccion_id': self.env.user.id, 'numero_revision': rev})
            rec._liberar_compras()


    def action_rechazar(self):
        for rec in self:
            if rec.state not in ('pending_tech', 'pending_dir'):
                raise UserError(_('Solo se rechaza una modificación en aprobación.'))
            grupo = GRUPO_TECNICO if rec.state == 'pending_tech' else GRUPO_DIRECCION
            if not self.env.su and not self.env.user.has_group(grupo):
                raise UserError(_('No tiene permiso para rechazar esta modificación en su etapa actual.'))
            # T0142: el rechazo exige observaciones (quedan en el historial)
            if not (rec.motivo_rechazo or '').strip():
                raise UserError(_('Capture el Motivo de rechazo de %s antes de rechazarla.') % rec.name)
            rec.state = 'rejected'
            rec._avisar_compras(_('La solicitud %(m)s fue RECHAZADA: %(r)s. La orden sigue bloqueada.', m=rec.name, r=rec.motivo_rechazo))

    def action_borrador(self):
        for rec in self:
            if rec.state != 'rejected':
                raise UserError(_('Solo una modificación rechazada regresa a Borrador.'))
            rec.with_context(gestion_obras_sistema=True).write({'state': 'draft', 'aprobo_tecnico_id': False, 'aprobo_direccion_id': False})

    # ---- T0142 ----
    def action_registrar_apu(self):
        # Precios Unitarios: el precio unitario de cada línea con desglose pasa a ser el PU autorizado del APU.
        exigir_nivel(self.env, GRUPO_PU, 'registrar el Análisis de Precio Unitario')
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('El APU se registra con la solicitud en Borrador.'))
            sin_apu = rec.linea_ids.filtered(lambda l: not l.apu_ids)
            if sin_apu:
                raise UserError(_('Capture el desglose del APU de cada línea: falta en %s.')
                                % ', '.join(sin_apu.mapped(lambda l: l.product_id.display_name or l.descripcion or '-')))
            for linea in rec.linea_ids:
                apu = self.env['gestion.obra.modificacion.apu'].search([('linea_id', '=', linea.id)])
                linea.precio_unitario = sum(apu.mapped('importe'))
                linea.importe = linea.precio_unitario * linea.cantidad
                # mismo criterio que el onchange de la línea: aditiva/extraordinario suman, deductiva resta
                linea.monto_efecto = -linea.importe if (linea.tipo_movimiento or rec.tipo_movimiento) == 'deductiva' else linea.importe
            rec._actualizar_monto_total()
            rec.write({'apu_responsable_id': self.env.user.id, 'apu_fecha': fields.Datetime.now()})
            rec._message_log(body=_('APU registrado por %(u)s: precio unitario autorizado aplicado a %(n)s línea(s).',
                                    u=self.env.user.name, n=len(rec.linea_ids)))

    def _avisar_compras(self, texto):
        """Aviso en la bitácora de cada compra ligada (lo ve Compras y el residente que sigue la requisición)."""
        for rec in self:
            for compra in rec.sudo().compra_ids:
                compra.message_post(body=texto, partner_ids=(compra.user_id.partner_id | compra.requisicion_ids.mapped('create_uid.partner_id')).ids,
                                    subtype_xmlid='mail.mt_comment', author_id=self.env.ref('base.partner_root').id)   # aviso automático

    def _liberar_compras(self):
        """T0142 paso 5-6: autorizada la aditiva y actualizado el Presupuesto Kontrol (REV), las compras ligadas quedan liberadas."""
        for rec in self:
            rec._avisar_compras(_('LIBERADA: la solicitud %(m)s (REV %(r)s) fue autorizada por %(u)s y actualizó el Presupuesto Kontrol. '
                                  'Ya se puede confirmar la orden de compra.', m=rec.name, r=rec.numero_revision, u=self.env.user.name))
            for compra in rec.sudo().compra_ids.filtered(lambda c: c.state in ('draft', 'sent', 'to approve') and c.user_id):
                compra.activity_schedule('mail.mail_activity_data_todo', user_id=compra.user_id.id,
                                         summary=_('Confirmar orden liberada (%s)') % rec.name)

    def action_ver_compras(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Órdenes de compra'), 'res_model': 'purchase.order', 'view_mode': 'list,form',
                'domain': [('id', 'in', self.sudo().compra_ids.ids)]}


class GestionObraModificacionLinea(models.Model):
    _name = 'gestion.obra.modificacion.linea'
    _description = 'Desglose de modificación presupuestal'
    _rec_name = 'descripcion'
    _rec_names_search = ['descripcion', 'product_id', 'partida_id']   # T0142: el APU elige la línea por su insumo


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
    precio_unitario = fields.Monetary(string='P.U.')
    # T0142: APU de la línea (desglose en gestion.obra.modificacion.apu)
    apu_ids = fields.One2many('gestion.obra.modificacion.apu', 'linea_id', string='Desglose APU')

    _sql_constraints = [('unique_tipo_modificacion', 'UNIQUE(modificacion_id, tipo_id)', 
        'No puedes registrar dos veces el mismo tipo de insumo en una modificación.'),]

    @api.depends('product_id', 'descripcion', 'partida_id', 'cantidad')
    def _compute_display_name(self):
        # T0142: nombre legible al elegir la línea en el APU (antes se veía "gestion.obra.modificacion.linea,ID")
        for line in self:
            nombre = line.product_id.display_name or line.descripcion or line.partida_id.display_name or _('Línea')
            line.display_name = f"{nombre} ({line.cantidad:g})" if line.cantidad else nombre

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
            if self.tipo_movimiento == 'extraordinario':
                self.monto_efecto = self.importe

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


class GestionObraModificacionApu(models.Model):
    """T0142 paso 3: Análisis de Precio Unitario de una línea de la solicitud extraordinaria/aditiva (materiales, mano de obra,
    equipo y herramienta por tipo de insumo). Lo captura Precios Unitarios con la solicitud en Borrador."""
    _name = 'gestion.obra.modificacion.apu'
    _description = 'Análisis de Precio Unitario (APU)'
    _order = 'linea_id, id'

    modificacion_id = fields.Many2one('gestion.obra.modificacion', string='Solicitud', required=True, ondelete='cascade', index=True)
    linea_id = fields.Many2one('gestion.obra.modificacion.linea', string='Línea', required=True, ondelete='cascade',
        domain="[('modificacion_id', '=', modificacion_id)]")
    currency_id = fields.Many2one(related='modificacion_id.currency_id', string='Moneda')
    tipo_insumo_id = fields.Many2one(related='product_id.tipo_insumo_id', string='Tipo de insumo', required=True,
        help='Material, mano de obra, equipo y herramienta... (catálogo de tipos de insumo).')
    product_id = fields.Many2one('product.product', string='Insumo')
    descripcion = fields.Char(string='Descripción')
    rendimiento = fields.Float(string='Cantidad / rendimiento', digits='Product Unit of Measure', default=1.0)
    costo_unitario = fields.Monetary(string='Costo unitario', help='Costo directo')
    indirecto = fields.Float(string='% Costos Indirectos')
    financiamiento = fields.Float(string='% Costos de Financiamiento')
    utilidad = fields.Float(string='% Utilidad')
    adicionales = fields.Float(string='% Cargos adicionales')
    importe = fields.Monetary(string='Importe', compute='_compute_importe', store=True)

    _sql_constraints = [('unique_linea_modificacion', 'UNIQUE(modificacion_id, linea_id, product_id)', 'No puedes registrar dos veces'),]

    @api.depends('rendimiento', 'costo_unitario')
    def _compute_importe(self):
        for rec in self:
            importe = rec.costo_unitario
            rec.importe = importe + (importe * (rec.indirecto/100)) + (importe * (rec.financiamiento/100)) + (importe * (rec.utilidad/100)) + (importe * (rec.adicionales/100))

    @api.constrains('linea_id', 'modificacion_id')
    def _check_linea(self):
        for rec in self:
            if rec.linea_id.modificacion_id != rec.modificacion_id:
                raise ValidationError(_('La línea del APU debe ser de la misma solicitud.'))

    def _bloqueado(self):
        return not self.env.context.get('gestion_obras_sistema') and any(a.modificacion_id.state != 'draft' for a in self)

    @api.model_create_multi
    def create(self, vals_list):
        apus = super().create(vals_list)
        if apus._bloqueado():
            raise UserError(_('El APU solo se captura con la solicitud en Borrador.'))
        return apus

    def write(self, vals):
        if self._bloqueado():
            raise UserError(_('El APU solo se edita con la solicitud en Borrador.'))
        return super().write(vals)

    def unlink(self):
        if self._bloqueado():
            raise UserError(_('El APU solo se edita con la solicitud en Borrador.'))
        return super().unlink()
