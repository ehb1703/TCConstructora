# -*- coding: utf-8 -*-
# T0139: Presupuesto Administrativo anual (modelo propio; Gaby, 18 y 22-dic-2026).
# - Captura: importe ANUAL por insumo administrativo y departamento (como el Excel de TC: GO01 Papelería $100,000 en cada departamento).
# - Control: por GRUPO (GO00 Gastos de oficina…) × departamento × mes, igual que el Presupuesto Kontrol controla por tipo de insumo.
# - Prorrateo: anual / 12 a centavos; el ajuste del redondeo en diciembre.
# - Aprobación de Nivel 1 (T0120) que congela la base; después cambia solo por modificaciones (aditiva, deductiva, traspaso) autorizadas,
#   cada una con su número de revisión, sin perder la base aprobada.
# Fuera por ahora: centro de costo (Gaby 5.3) y candado en compras (fase 2).
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round, float_is_zero

from .seguridad import NIVEL_1, NIVEL_4, exigir_nivel

MESES = [('%02d' % m, n) for m, n in enumerate(['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre',
                                                 'Noviembre', 'Diciembre'], 1)]
SISTEMA = 'presupuesto_admin_sistema'
# Valor del contexto con el que SOLO el propio módulo escribe estados y renglones calculados. Es un objeto de Python: no se puede enviar
# por RPC (JSON), así que un usuario no puede saltarse el candado mandando el contexto (revisión 22-dic-2026).
_TOKEN = object()
CAMPOS_FLUJO = {'state', 'envio_id', 'aprobo_id', 'fecha_aprobacion', 'numero_revision', 'reabierto', 'reabrio_id', 'fecha_reapertura'}
CAMPOS_MODIFICACION = {'state', 'numero_revision', 'autorizo_id', 'name'}


def es_sistema(env):
    return env.context.get(SISTEMA) is _TOKEN


def prorratear(importe, meses=12):
    """Reparte un importe en `meses` partes iguales a centavos que suman exactamente el importe: la última absorbe el redondeo."""
    parte = float_round(importe / float(meses), precision_digits=2)
    return [parte] * (meses - 1) + [float_round(importe - parte * (meses - 1), precision_digits=2)]


class PresupuestoAdmin(models.Model):
    _name = 'gestion.presupuesto.admin'
    _description = 'Presupuesto Administrativo anual'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'ejercicio desc, company_id'

    name = fields.Char(string='Presupuesto', compute='_compute_name', store=True)
    # Año como texto de 4 dígitos: como número, Odoo lo mostraba con separador de miles ("2,027")
    ejercicio = fields.Char(string='Ejercicio', size=4, required=True, tracking=True, default=lambda self: str(fields.Date.today().year + 1))
    company_id = fields.Many2one('res.company', string='Empresa', required=True, default=lambda self: self.env.company, tracking=True)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Moneda')
    state = fields.Selection([('draft', 'Borrador'), ('in_revision', 'En revisión'), ('approved', 'Aprobado')],
        string='Estado', default='draft', required=True, tracking=True, copy=False)
    insumo_ids = fields.One2many('gestion.presupuesto.admin.insumo', 'presupuesto_id', string='Importes anuales', copy=True)
    linea_ids = fields.One2many('gestion.presupuesto.admin.linea', 'presupuesto_id', string='Detalle mensual', copy=False)
    modificacion_ids = fields.One2many('gestion.presupuesto.admin.modificacion', 'presupuesto_id', string='Modificaciones', copy=False)
    monto_base = fields.Monetary(string='Base aprobada', compute='_compute_totales', store=True,
        help='Suma de los importes anuales capturados (lo que aprueba Dirección).')
    monto_vigente = fields.Monetary(string='Presupuesto vigente', compute='_compute_vigente',
        help='Base aprobada más las modificaciones autorizadas.')
    numero_revision = fields.Integer(string='Revisión vigente (REV)', readonly=True, copy=False, default=0)
    prorrateo_vigente = fields.Boolean(string='Prorrateo al día', compute='_compute_vigente',
        help='El detalle mensual corresponde a los importes capturados.')
    envio_id = fields.Many2one('res.users', string='Envió a revisión', readonly=True, copy=False)
    aprobo_id = fields.Many2one('res.users', string='Aprobó', readonly=True, copy=False, tracking=True)
    fecha_aprobacion = fields.Datetime(string='Fecha de aprobación (congelamiento)', readonly=True, copy=False, tracking=True)
    modificacion_count = fields.Integer(compute='_compute_vigente')
    notas = fields.Text(string='Notas')
    # Reapertura de un presupuesto aprobado (solo Administrador Financiero; Gaby, 22-dic): queda marcado para que sea identificable
    reabierto = fields.Boolean(string='Reabierto', readonly=True, copy=False, tracking=True)
    reabrio_id = fields.Many2one('res.users', string='Reabrió', readonly=True, copy=False)
    fecha_reapertura = fields.Datetime(string='Fecha de reapertura', readonly=True, copy=False)
    motivo_reapertura = fields.Text(string='Motivo de la reapertura', copy=False, tracking=True)

    _sql_constraints = [('empresa_ejercicio_uniq', 'unique(company_id, ejercicio)', 'Ya existe un Presupuesto Administrativo de esa empresa para ese ejercicio.')]

    @api.depends('ejercicio', 'company_id')
    def _compute_name(self):
        for rec in self:
            rec.name = _('PRESUPUESTO ADMINISTRATIVO %(e)s - %(c)s', e=rec.ejercicio or '', c=rec.company_id.name or '')

    @api.depends('insumo_ids.importe_anual')
    def _compute_totales(self):
        for rec in self:
            rec.monto_base = sum(rec.insumo_ids.mapped('importe_anual'))

    @api.depends('linea_ids.importe', 'insumo_ids.importe_anual', 'insumo_ids.department_id', 'modificacion_ids.state')
    def _compute_vigente(self):
        for rec in self:
            rec.monto_vigente = sum(rec.linea_ids.mapped('importe'))
            base = rec.linea_ids.filtered(lambda l: not l.modificacion_id)
            rec.prorrateo_vigente = bool(base) and rec._firma_prorrateo() == {(l.insumo_line_id.id, l.mes, round(l.importe, 2)) for l in base}
            rec.modificacion_count = len(rec.modificacion_ids)

    @api.constrains('ejercicio')
    def _check_ejercicio(self):
        for rec in self:
            if not (rec.ejercicio or '').isdigit() or not 2000 <= int(rec.ejercicio) <= 2100:
                raise ValidationError(_('El ejercicio debe ser un año (ej. 2027).'))

    def _firma_prorrateo(self):
        self.ensure_one()
        # los renglones con base 0 creados por una modificación no tienen prorrateo base
        con_base = set(self.linea_ids.filtered(lambda l: not l.modificacion_id).insumo_line_id.ids)
        renglones = self.insumo_ids.filtered(lambda r: r.importe_anual or self.state == 'draft' or r.id in con_base)
        return {(ins.id, '%02d' % mes, round(parte, 2)) for ins in renglones for mes, parte in enumerate(prorratear(ins.importe_anual), 1)}

    def _exigir_borrador(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('El presupuesto %s ya no está en Borrador: se modifica con una solicitud de modificación.') % rec.name)

    def write(self, vals):
        if not es_sistema(self.env):
            if CAMPOS_FLUJO & set(vals):
                raise UserError(_('El estado del presupuesto solo cambia con sus botones (Enviar a revisión, Aprobar, Regresar a Borrador).'))
            if 'motivo_reapertura' in vals and any(r.state != 'approved' for r in self):
                raise UserError(_('El motivo de reapertura se captura con el presupuesto aprobado, antes de reabrirlo.'))
            if set(vals) - {'notas', 'message_main_attachment_id', 'motivo_reapertura'}:
                self._exigir_borrador()
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not es_sistema(self.env) and any(CAMPOS_FLUJO & set(v) and v.get('state', 'draft') != 'draft' for v in vals_list):
            raise UserError(_('Un presupuesto nuevo empieza en Borrador.'))
        return super().create([{k: v for k, v in vals.items() if k not in CAMPOS_FLUJO or es_sistema(self.env)} for vals in vals_list])

    def unlink(self):
        self._exigir_borrador()
        if self.modificacion_ids.filtered(lambda m: m.state == 'approved'):
            raise UserError(_('El presupuesto tiene modificaciones autorizadas: no se puede borrar.'))
        return super().unlink()

    # --- flujo --------------------------------------------------------------------------------------------------------------------
    def action_prorratear(self):
        exigir_nivel(self.env, NIVEL_4, 'prorratear el Presupuesto Administrativo')
        self._exigir_borrador()
        Linea = self.env['gestion.presupuesto.admin.linea'].with_context(**{SISTEMA: _TOKEN})
        for rec in self:
            if not rec.insumo_ids:
                raise UserError(_('Capture o importe los importes anuales por insumo y departamento.'))
            rec.linea_ids.filtered(lambda l: not l.modificacion_id).with_context(**{SISTEMA: _TOKEN}).unlink()   # las modificaciones se conservan
            Linea.create([{'presupuesto_id': rec.id, 'insumo_line_id': ins.id, 'mes': '%02d' % mes, 'importe': parte}
                          for ins in rec.insumo_ids for mes, parte in enumerate(prorratear(ins.importe_anual), 1)])
            rec._message_log(body=_('Prorrateo mensual generado: %(n)s importes anuales × 12 meses.', n=len(rec.insumo_ids)))
        return True

    def action_enviar(self):
        exigir_nivel(self.env, NIVEL_4, 'enviar a revisión el Presupuesto Administrativo')
        self._exigir_borrador()
        for rec in self:
            if not rec.insumo_ids:
                raise UserError(_('Capture o importe los importes anuales por insumo y departamento.'))
            if not rec.prorrateo_vigente:
                raise UserError(_('El detalle mensual no corresponde a los importes actuales: presione "Prorratear" antes de enviar.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'in_revision', 'envio_id': self.env.uid})
        return True

    def action_aprobar(self):
        exigir_nivel(self.env, NIVEL_1, 'aprobar el Presupuesto Administrativo')
        for rec in self:
            if rec.state != 'in_revision':
                raise UserError(_('Solo se aprueba un presupuesto En revisión.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'approved', 'aprobo_id': self.env.uid, 'fecha_aprobacion': fields.Datetime.now()})
        return True

    def action_regresar_borrador(self):
        exigir_nivel(self.env, NIVEL_1, 'regresar a Borrador el Presupuesto Administrativo')
        for rec in self:
            if rec.state != 'in_revision':
                raise UserError(_('Solo un presupuesto En revisión regresa a Borrador; el aprobado cambia con modificaciones.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'draft'})
        return True

    def action_reabrir(self):
        """Regresa un presupuesto APROBADO a Borrador. Solo el Administrador Financiero (account.group_account_manager), con motivo; queda
        marcado como reabierto (aviso en el formulario, columna en la lista y nota en el historial). Las modificaciones autorizadas se conservan."""
        if not self.env.su and not self.env.user.has_group('account.group_account_manager'):
            raise UserError(_('Solo un Administrador Financiero puede reabrir un presupuesto aprobado.'))
        for rec in self:
            if rec.state != 'approved':
                raise UserError(_('Solo se reabre un presupuesto aprobado.'))
            if not (rec.motivo_reapertura or '').strip():
                raise UserError(_('Escriba el Motivo de la reapertura.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'draft', 'reabierto': True, 'reabrio_id': self.env.uid,
                                                         'fecha_reapertura': fields.Datetime.now()})
            rec._message_log(body=_('PRESUPUESTO REABIERTO por %(u)s. Motivo: %(m)s', u=self.env.user.name, m=rec.motivo_reapertura))
        return True

    def action_importar(self):
        self.ensure_one()
        self._exigir_borrador()
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.importar', 'view_mode': 'form', 'target': 'new',
                'name': _('Importar importes anuales'), 'context': {'default_presupuesto_id': self.id}}

    def action_nueva_modificacion(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_('Las modificaciones se hacen sobre el presupuesto aprobado.'))
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.modificacion', 'view_mode': 'form',
                'name': _('Modificación del Presupuesto Administrativo'), 'context': {'default_presupuesto_id': self.id}}

    def action_ver_modificaciones(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.modificacion', 'view_mode': 'list,form',
                'name': _('Modificaciones: %s') % self.name, 'domain': [('presupuesto_id', '=', self.id)], 'context': {'default_presupuesto_id': self.id}}

    def action_ver_control(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.linea', 'name': _('Control: %s') % self.name,
                'view_mode': 'pivot,list,graph', 'domain': [('presupuesto_id', '=', self.id)]}

    def _saldo_vigente(self, grupo, departamento, mes):
        """Presupuesto vigente de un grupo (tipo de gasto) en un departamento y mes: base + modificaciones autorizadas (para la fase 2)."""
        self.ensure_one()
        return sum(self.linea_ids.filtered(lambda l: l.categoria_insumo_id == grupo and l.department_id == departamento and l.mes == mes).mapped('importe'))


class _RenglonBloqueado(models.AbstractModel):
    """Renglones de un presupuesto: solo se tocan con el presupuesto en Borrador (el aprobado cambia con modificaciones)."""
    _name = 'gestion.presupuesto.admin.renglon'
    _description = 'Renglón de Presupuesto Administrativo (candado)'

    def _exigir_borrador_padre(self, presupuestos):
        if es_sistema(self.env):
            return
        presupuestos._exigir_borrador()

    @api.model_create_multi
    def create(self, vals_list):
        # antes de insertar: con el presupuesto aprobado el aviso claro va primero que cualquier error de la base (p. ej. renglón repetido)
        self._exigir_borrador_padre(self.env['gestion.presupuesto.admin'].browse({v['presupuesto_id'] for v in vals_list if v.get('presupuesto_id')}))
        return super().create(vals_list)

    def write(self, vals):
        self._exigir_borrador_padre(self.presupuesto_id)
        res = super().write(vals)
        self._exigir_borrador_padre(self.presupuesto_id)
        return res

    def unlink(self):
        self._exigir_borrador_padre(self.presupuesto_id)
        return super().unlink()


class PresupuestoAdminInsumo(models.Model):
    _name = 'gestion.presupuesto.admin.insumo'
    _inherit = ['gestion.presupuesto.admin.renglon']
    _description = 'Importe anual de un insumo administrativo en un departamento'
    _order = 'categoria_insumo_id, product_id, department_id'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='presupuesto_id.company_id')
    currency_id = fields.Many2one(related='presupuesto_id.currency_id')
    product_id = fields.Many2one('product.template', string='Insumo', required=True, domain=[('presupuesto_administrativo', '=', True)])
    codigo = fields.Char(related='product_id.default_code', string='Código')
    categoria_insumo_id = fields.Many2one(related='product_id.categoria_insumo_id', string='Grupo (tipo de gasto)', store=True)
    department_id = fields.Many2one('hr.department', string='Departamento', required=True, domain="[('company_id', 'in', [company_id, False])]")
    base_presupuesto = fields.Selection([('H', 'Histórico'), ('P', 'Base cero')], string='H/P',
        help='Informativo: H = con base en el histórico; P = base cero.')
    importe_anual = fields.Monetary(string='Importe anual', required=True)
    importe_mensual = fields.Monetary(string='Mensual (ene-nov)', compute='_compute_importe_mensual')
    importe_vigente = fields.Monetary(string='Vigente (con modificaciones)', compute='_compute_importe_vigente')

    _sql_constraints = [('insumo_departamento_uniq', 'unique(presupuesto_id, product_id, department_id)',
                         'El insumo ya tiene importe en ese departamento en este presupuesto.')]

    @api.depends('importe_anual')
    def _compute_importe_mensual(self):
        for rec in self:
            rec.importe_mensual = prorratear(rec.importe_anual)[0]

    @api.depends('presupuesto_id.state', 'importe_anual', 'presupuesto_id.linea_ids.importe')
    def _compute_importe_vigente(self):
        sumas = dict(self.env['gestion.presupuesto.admin.linea']._read_group([('insumo_line_id', 'in', self.ids)], ['insumo_line_id'], ['importe:sum']))
        for rec in self:
            rec.importe_vigente = sumas.get(rec, 0.0) if rec.presupuesto_id.state == 'approved' else rec.importe_anual

    def _con_modificaciones(self):
        return self.filtered(lambda r: self.env['gestion.presupuesto.admin.linea'].sudo().search_count(
            [('insumo_line_id', '=', r.id), ('modificacion_id', '!=', False)]))

    def write(self, vals):
        # un renglón con modificaciones autorizadas no cambia de insumo ni de departamento (su efecto se movería en silencio) — revisión 22-dic
        if not es_sistema(self.env) and {'product_id', 'department_id'} & set(vals) and self._con_modificaciones():
            raise UserError(_('El renglón tiene modificaciones autorizadas: no se puede cambiar su insumo ni su departamento.'))
        return super().write(vals)

    def unlink(self):
        if not es_sistema(self.env) and self._con_modificaciones():
            raise UserError(_('El renglón tiene modificaciones autorizadas: no se puede borrar (se perdería su efecto).'))
        return super().unlink()

    @api.constrains('importe_anual', 'product_id', 'department_id')
    def _check_importe(self):
        for rec in self:
            if rec.importe_anual < 0:
                raise ValidationError(_('El importe anual de %s no puede ser negativo.') % rec.product_id.display_name)
            if not rec.product_id.presupuesto_administrativo:
                raise ValidationError(_('%s no es un insumo del Presupuesto Administrativo.') % rec.product_id.display_name)
            if rec.department_id.company_id and rec.department_id.company_id != rec.presupuesto_id.company_id:
                raise ValidationError(_('El departamento %s es de otra empresa que el presupuesto.') % rec.department_id.display_name)


class PresupuestoAdminLinea(models.Model):
    _name = 'gestion.presupuesto.admin.linea'
    _inherit = ['gestion.presupuesto.admin.renglon']
    _description = 'Detalle mensual del Presupuesto Administrativo (insumo × departamento × mes)'
    _order = 'presupuesto_id, mes, department_id, product_id'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, ondelete='cascade', index=True)
    ejercicio = fields.Char(related='presupuesto_id.ejercicio', store=True)
    company_id = fields.Many2one(related='presupuesto_id.company_id', store=True)
    currency_id = fields.Many2one(related='presupuesto_id.currency_id')
    estado = fields.Selection(related='presupuesto_id.state', string='Estado')
    insumo_line_id = fields.Many2one('gestion.presupuesto.admin.insumo', string='Importe anual', required=True, ondelete='cascade')
    product_id = fields.Many2one(related='insumo_line_id.product_id', string='Insumo', store=True)
    categoria_insumo_id = fields.Many2one(related='insumo_line_id.categoria_insumo_id', string='Grupo (tipo de gasto)', store=True)
    department_id = fields.Many2one(related='insumo_line_id.department_id', string='Departamento', store=True)
    mes = fields.Selection(MESES, string='Mes', required=True)
    importe = fields.Monetary(string='Importe', readonly=True)
    modificacion_id = fields.Many2one('gestion.presupuesto.admin.modificacion', string='Modificación', ondelete='cascade', index=True,
        help='Vacío: base aprobada. Con valor: efecto de una modificación autorizada.')
    origen = fields.Char(string='Origen', compute='_compute_origen', store=True)

    @api.depends('modificacion_id', 'modificacion_id.name')
    def _compute_origen(self):
        for rec in self:
            rec.origen = rec.modificacion_id.name or _('BASE')

    def _exigir_borrador_padre(self, presupuestos):
        # el detalle mensual solo lo generan "Prorratear" y las modificaciones autorizadas; a mano no se captura ni se corrige
        if not es_sistema(self.env):
            raise UserError(_('El detalle mensual se genera con "Prorratear" o con una modificación autorizada; no se captura a mano.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._exigir_borrador_padre(None)   # antes de insertar
        return super(_RenglonBloqueado, self).create(vals_list)


class PresupuestoAdminModificacion(models.Model):
    """Aditiva, deductiva o traspaso sobre el presupuesto aprobado (como las modificaciones del Presupuesto Kontrol): Nivel 4 la captura y
    envía, Nivel 1 la autoriza. Afecta la partida del mes indicado y sube la revisión (REV). Un traspaso es dentro del mismo departamento."""
    _name = 'gestion.presupuesto.admin.modificacion'
    _description = 'Modificación del Presupuesto Administrativo'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Folio', readonly=True, copy=False, default='/')
    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, ondelete='cascade', index=True,
        domain=[('state', '=', 'approved')])
    company_id = fields.Many2one(related='presupuesto_id.company_id', store=True)
    currency_id = fields.Many2one(related='presupuesto_id.currency_id')
    tipo = fields.Selection([('aditiva', 'Aditiva'), ('deductiva', 'Deductiva'), ('traspaso', 'Traspaso')], string='Tipo', required=True,
        default='aditiva', tracking=True)
    mes_aplicacion = fields.Selection(MESES, string='Mes', required=True, tracking=True,
        default=lambda self: '%02d' % fields.Date.today().month,
        help='Mes de la partida que se modifica (como en el documento de TC: "Activos Fijos - Marzo 2027").')
    justificacion = fields.Text(string='Justificación', required=True)
    state = fields.Selection([('draft', 'Borrador'), ('pending', 'Por autorizar'), ('approved', 'Autorizada'), ('rejected', 'Rechazada')],
        string='Estado', default='draft', required=True, tracking=True, copy=False)
    linea_ids = fields.One2many('gestion.presupuesto.admin.modificacion.linea', 'modificacion_id', string='Movimientos', copy=True)
    monto_neto = fields.Monetary(string='Efecto neto', compute='_compute_monto_neto', store=True)
    numero_revision = fields.Integer(string='REV', readonly=True, copy=False)
    autorizo_id = fields.Many2one('res.users', string='Autorizó', readonly=True, copy=False)
    motivo_rechazo = fields.Text(string='Motivo de rechazo')

    @api.depends('linea_ids.monto_efecto')
    def _compute_monto_neto(self):
        for rec in self:
            rec.monto_neto = sum(rec.linea_ids.mapped('monto_efecto'))

    @api.model_create_multi
    def create(self, vals_list):
        if not es_sistema(self.env):
            if any(v.get('state', 'draft') != 'draft' for v in vals_list):
                raise UserError(_('Una modificación nueva empieza en Borrador.'))
            vals_list = [{k: v for k, v in vals.items() if k not in CAMPOS_MODIFICACION} for vals in vals_list]
        mods = super().create(vals_list)
        for m in mods:
            if m.presupuesto_id.state != 'approved':
                raise UserError(_('Las modificaciones se hacen sobre el presupuesto aprobado.'))
            m.with_context(**{SISTEMA: _TOKEN}).name = 'MODADM-%s-%04d' % (m.presupuesto_id.ejercicio, m.id)
        return mods

    def write(self, vals):
        if not es_sistema(self.env):
            if CAMPOS_MODIFICACION & set(vals):
                raise UserError(_('El estado de la modificación solo cambia con sus botones.'))
            if 'motivo_rechazo' in vals and any(m.state != 'pending' for m in self):
                raise UserError(_('El motivo de rechazo se captura con la modificación Por autorizar.'))
            if set(vals) - {'motivo_rechazo', 'message_main_attachment_id'} and any(m.state != 'draft' for m in self):
                raise UserError(_('La modificación solo se edita en Borrador.'))
        return super().write(vals)

    def unlink(self):
        if any(m.state not in ('draft', 'rejected') for m in self):
            raise UserError(_('Solo se borran modificaciones en Borrador o rechazadas.'))
        return super().unlink()

    def _validar(self):
        for m in self:
            if not m.linea_ids:
                raise UserError(_('Capture los movimientos de la modificación.'))
            if any(l.monto <= 0 for l in m.linea_ids):
                raise UserError(_('Capture montos mayores a 0 (en una deductiva o en el origen de un traspaso, el monto que se reduce).'))
            if m.tipo == 'traspaso':
                if not m.linea_ids.filtered(lambda l: l.sentido == 'origen') or not m.linea_ids.filtered(lambda l: l.sentido == 'destino'):
                    raise UserError(_('Un traspaso lleva al menos un origen (de donde sale) y un destino (a donde entra).'))
                if not float_is_zero(m.monto_neto, precision_digits=2):
                    raise UserError(_('En un traspaso lo que sale debe ser igual a lo que entra (diferencia: %s).') % f'{m.monto_neto:,.2f}')
                if len(m.linea_ids.department_id) > 1:
                    raise UserError(_('Un traspaso es entre insumos del mismo departamento (sin aumentar su techo): use una aditiva y una '
                                      'deductiva para mover presupuesto entre departamentos.'))
            # el efecto NETO por renglón (insumo × departamento) no puede dejar negativo ningún mes: se suman todos los movimientos del mismo
            # renglón (dos reducciones juntas, o un traspaso con varios orígenes) antes de comparar (revisión 22-dic-2026)
            meses = int(m.mes_aplicacion)
            netos = {}
            for l in m.linea_ids:
                netos[(l.product_id, l.department_id)] = netos.get((l.product_id, l.department_id), 0.0) + l.monto_efecto
            for (producto, depto), neto in netos.items():
                if float_compare(neto, 0, precision_digits=2) >= 0:
                    continue
                renglon = m.presupuesto_id.insumo_ids.filtered(lambda r: r.product_id == producto and r.department_id == depto)
                if not renglon:
                    raise UserError(_('%(p)s no tiene presupuesto en %(d)s: no se puede reducir.', p=producto.display_name, d=depto.name))
                vigentes = {mes: sum(m.presupuesto_id.linea_ids.filtered(lambda x: x.insumo_line_id == renglon and x.mes == mes).mapped('importe'))
                            for mes in [m.mes_aplicacion]}
                for mes, parte in [(m.mes_aplicacion, neto)]:
                    if float_compare(vigentes[mes] + parte, 0, precision_digits=2) < 0:
                        raise UserError(_('La reducción de %(p)s en %(d)s deja el mes %(m)s en negativo (disponible %(v)s).',
                                          p=producto.display_name, d=depto.name, m=dict(MESES)[mes], v=f'{vigentes[mes]:,.2f}'))

    def _validar_consumo(self):
        """Una deductiva o el origen de un traspaso no puede dejar el mes del grupo × departamento por debajo de lo ya consumido en compras
        (comprometido + real; T0139 fase 2)."""
        self.env.flush_all()   # vista SQL: escribir lo pendiente antes de leer
        Control = self.env['gestion.presupuesto.admin.control'].sudo()
        for m in self:
            netos = {}
            for l in m.linea_ids:
                k = (l.product_id.categoria_insumo_id, l.department_id)
                netos[k] = netos.get(k, 0.0) + l.monto_efecto
            for (grupo, depto), neto in netos.items():
                if float_compare(neto, 0, precision_digits=2) >= 0:
                    continue
                saldo = sum(Control.search([('presupuesto_id', '=', m.presupuesto_id.id), ('mes', '=', m.mes_aplicacion),
                                            ('categoria_insumo_id', '=', grupo.id), ('department_id', '=', depto.id)]).mapped('saldo'))
                if float_compare(saldo + neto, 0, precision_digits=2) < 0:
                    raise UserError(_('La reducción deja al grupo %(g)s de %(d)s en %(m)s por debajo de lo ya comprado (saldo disponible %(s)s).',
                                      g=grupo.display_name, d=depto.name, m=dict(MESES)[m.mes_aplicacion], s=f'{saldo:,.2f}'))

    def action_enviar(self):
        exigir_nivel(self.env, NIVEL_4, 'enviar la modificación del Presupuesto Administrativo')
        for m in self:
            if m.state != 'draft':
                raise UserError(_('Solo se envía una modificación en Borrador.'))
        self._validar()
        self._validar_consumo()
        self.with_context(**{SISTEMA: _TOKEN}).write({'state': 'pending'})
        return True

    def action_autorizar(self):
        exigir_nivel(self.env, NIVEL_1, 'autorizar la modificación del Presupuesto Administrativo')
        for m in self:
            if m.state != 'pending':
                raise UserError(_('Solo se autoriza una modificación Por autorizar.'))
            if m.presupuesto_id.state != 'approved':
                raise UserError(_('El presupuesto no está aprobado.'))
        self._validar()
        self._validar_consumo()
        sistema = {SISTEMA: _TOKEN}
        for m in self:
            pres = m.presupuesto_id
            Insumo = self.env['gestion.presupuesto.admin.insumo'].with_context(**sistema)
            vals = []
            for l in m.linea_ids:
                renglon = pres.insumo_ids.filtered(lambda r: r.product_id == l.product_id and r.department_id == l.department_id)
                if not renglon:   # aditiva o destino de traspaso de un insumo/departamento nuevo: se agrega con base 0
                    renglon = Insumo.create({'presupuesto_id': pres.id, 'product_id': l.product_id.id, 'department_id': l.department_id.id,
                                             'importe_anual': 0})
                vals.append({'presupuesto_id': pres.id, 'insumo_line_id': renglon.id, 'mes': m.mes_aplicacion, 'importe': l.monto_efecto,
                             'modificacion_id': m.id})
            self.env['gestion.presupuesto.admin.linea'].with_context(**sistema).create(vals)
            rev = pres.numero_revision + 1
            pres.with_context(**sistema).write({'numero_revision': rev})
            m.with_context(**sistema).write({'state': 'approved', 'numero_revision': rev, 'autorizo_id': self.env.uid})
            pres._message_log(body=_('Modificación %(f)s (%(t)s) autorizada: efecto neto %(n)s en %(m)s. Revisión REV %(r)s.',
                                     f=m.name, t=dict(m._fields['tipo'].selection)[m.tipo], n=f'{m.monto_neto:,.2f}',
                                     m=dict(MESES)[m.mes_aplicacion], r=rev))
        return True

    def action_rechazar(self):
        exigir_nivel(self.env, NIVEL_1, 'rechazar la modificación del Presupuesto Administrativo')
        for m in self:
            if m.state != 'pending':
                raise UserError(_('Solo se rechaza una modificación Por autorizar.'))
            if not (m.motivo_rechazo or '').strip():
                raise UserError(_('Escriba el Motivo de rechazo.'))
        self.with_context(**{SISTEMA: _TOKEN}).write({'state': 'rejected'})
        return True

    def action_borrador(self):
        exigir_nivel(self.env, NIVEL_4, 'regresar a Borrador la modificación')
        for m in self:
            if m.state != 'rejected':
                raise UserError(_('Solo una modificación rechazada regresa a Borrador.'))
        self.with_context(**{SISTEMA: _TOKEN}).write({'state': 'draft'})
        return True


class PresupuestoAdminModificacionLinea(models.Model):
    _name = 'gestion.presupuesto.admin.modificacion.linea'
    _description = 'Movimiento de una modificación del Presupuesto Administrativo'

    modificacion_id = fields.Many2one('gestion.presupuesto.admin.modificacion', string='Modificación', required=True, ondelete='cascade', index=True)
    tipo = fields.Selection(related='modificacion_id.tipo')
    company_id = fields.Many2one(related='modificacion_id.company_id')
    currency_id = fields.Many2one(related='modificacion_id.currency_id')
    sentido = fields.Selection([('origen', 'Sale de'), ('destino', 'Entra a')], string='Sentido (traspaso)', default='destino')
    product_id = fields.Many2one('product.template', string='Insumo', required=True, domain=[('presupuesto_administrativo', '=', True)])
    categoria_insumo_id = fields.Many2one(related='product_id.categoria_insumo_id', string='Grupo')
    department_id = fields.Many2one('hr.department', string='Departamento', required=True, domain="[('company_id', 'in', [company_id, False])]")
    monto = fields.Monetary(string='Monto', required=True)
    monto_efecto = fields.Monetary(string='Efecto', compute='_compute_monto_efecto', store=True)

    @api.depends('monto', 'modificacion_id.tipo', 'sentido')
    def _compute_monto_efecto(self):
        for l in self:
            reduce = l.modificacion_id.tipo == 'deductiva' or (l.modificacion_id.tipo == 'traspaso' and l.sentido == 'origen')
            l.monto_efecto = -abs(l.monto) if reduce else abs(l.monto)

    def _exigir_borrador(self):
        if not es_sistema(self.env) and any(l.modificacion_id.state != 'draft' for l in self):
            raise UserError(_('Los movimientos solo se editan con la modificación en Borrador.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not es_sistema(self.env):
            mods = self.env['gestion.presupuesto.admin.modificacion'].browse({v['modificacion_id'] for v in vals_list if v.get('modificacion_id')})
            if any(m.state != 'draft' for m in mods):
                raise UserError(_('Los movimientos solo se editan con la modificación en Borrador.'))
        return super().create(vals_list)

    def write(self, vals):
        self._exigir_borrador()
        if vals.get('modificacion_id') and not es_sistema(self.env):
            if self.env['gestion.presupuesto.admin.modificacion'].browse(vals['modificacion_id']).state != 'draft':
                raise UserError(_('Los movimientos solo se editan con la modificación en Borrador.'))
        return super().write(vals)

    def unlink(self):
        self._exigir_borrador()
        return super().unlink()

    @api.constrains('department_id', 'modificacion_id')
    def _check_empresa(self):
        for l in self:
            if l.department_id.company_id and l.department_id.company_id != l.modificacion_id.company_id:
                raise ValidationError(_('El departamento %s es de otra empresa que el presupuesto.') % l.department_id.display_name)
