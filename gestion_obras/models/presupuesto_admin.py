# -*- coding: utf-8 -*-
# T0139: Presupuesto Administrativo anual. Modelo propio (Gaby, 18-dic-2026: ligado al control pero con sus propios lineamientos):
# importes ANUALES por insumo administrativo → prorrateo mensual igual (anual/12 a centavos; el redondeo se ajusta en diciembre) →
# reparto por departamento (hr.department actuales, un solo % por departamento) → aprobación de Nivel 1 (T0120) que lo congela.
# Fuera por ahora: centro de costo (Gaby 5.3) y candado en compras (fase 2).
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round

from .seguridad import NIVEL_1, NIVEL_4, exigir_nivel

MESES = [('%02d' % m, n) for m, n in enumerate(['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre',
                                            'Noviembre', 'Diciembre'], 1)]
SISTEMA = 'presupuesto_admin_sistema'
# Valor del contexto con el que SOLO el propio módulo escribe estados y renglones calculados. Es un objeto de Python: no se puede enviar
# por RPC (JSON), así que un usuario no puede saltarse el candado mandando el contexto (revisión 22-dic-2026).
_TOKEN = object()
CAMPOS_FLUJO = {'state', 'envio_id', 'aprobo_id', 'fecha_aprobacion'}


def es_sistema(env):
    return env.context.get(SISTEMA) is _TOKEN


def prorratear_anual(anual):
    """Doce importes a centavos que suman exactamente el anual: enero-noviembre = anual/12 redondeado; diciembre absorbe la diferencia."""
    mensual = float_round(anual / 12.0, precision_digits=2)
    return [mensual] * 11 + [float_round(anual - mensual * 11, precision_digits=2)]


def repartir(importe, porcentajes):
    """Reparte un importe por porcentaje a centavos sin perder ni sobrar: la diferencia del redondeo va al de mayor porcentaje."""
    partes = [float_round(importe * p / 100.0, precision_digits=2) for p in porcentajes]
    if partes:
        mayor = max(range(len(porcentajes)), key=lambda i: porcentajes[i])
        partes[mayor] = float_round(partes[mayor] + importe - sum(partes), precision_digits=2)
    return partes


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
    state = fields.Selection([('draft', 'Borrador'), ('in_revision', 'En revisión'), ('approved', 'Aprobado (congelado)')],
        string='Estado', default='draft', required=True, tracking=True, copy=False)
    insumo_ids = fields.One2many('gestion.presupuesto.admin.insumo', 'presupuesto_id', string='Insumos', copy=True)
    reparto_ids = fields.One2many('gestion.presupuesto.admin.reparto', 'presupuesto_id', string='Reparto por departamento', copy=True)
    linea_ids = fields.One2many('gestion.presupuesto.admin.linea', 'presupuesto_id', string='Detalle mensual', copy=False)
    monto_anual = fields.Monetary(string='Total anual', compute='_compute_totales', store=True)
    porcentaje_total = fields.Float(string='% repartido', compute='_compute_totales', store=True)
    monto_prorrateado = fields.Monetary(string='Total prorrateado', compute='_compute_prorrateado')
    prorrateo_vigente = fields.Boolean(string='Prorrateo al día', compute='_compute_prorrateado',
        help='El detalle mensual corresponde a los importes y al reparto capturados.')
    envio_id = fields.Many2one('res.users', string='Envió a revisión', readonly=True, copy=False)
    aprobo_id = fields.Many2one('res.users', string='Aprobó', readonly=True, copy=False, tracking=True)
    fecha_aprobacion = fields.Datetime(string='Fecha de aprobación (congelamiento)', readonly=True, copy=False, tracking=True)
    notas = fields.Text(string='Notas')

    _sql_constraints = [('empresa_ejercicio_uniq', 'unique(company_id, ejercicio)', 'Ya existe un Presupuesto Administrativo de esa empresa para ese ejercicio.')]

    @api.depends('ejercicio', 'company_id')
    def _compute_name(self):
        for rec in self:
            rec.name = _('PRESUPUESTO ADMINISTRATIVO %(e)s - %(c)s', e=rec.ejercicio or '', c=rec.company_id.name or '')

    @api.depends('insumo_ids.importe_anual', 'reparto_ids.porcentaje')
    def _compute_totales(self):
        for rec in self:
            rec.monto_anual = sum(rec.insumo_ids.mapped('importe_anual'))
            rec.porcentaje_total = sum(rec.reparto_ids.mapped('porcentaje'))

    @api.depends('linea_ids.importe', 'insumo_ids.importe_anual', 'reparto_ids.porcentaje', 'reparto_ids.department_id')
    def _compute_prorrateado(self):
        for rec in self:
            rec.monto_prorrateado = sum(rec.linea_ids.mapped('importe'))
            rec.prorrateo_vigente = bool(rec.linea_ids) and rec._firma_prorrateo() == rec._firma_lineas()

    @api.constrains('ejercicio')
    def _check_ejercicio(self):
        for rec in self:
            if not (rec.ejercicio or '').isdigit() or not 2000 <= int(rec.ejercicio) <= 2100:
                raise ValidationError(_('El ejercicio debe ser un año (ej. 2027).'))

    # --- integridad ---------------------------------------------------------------------------------------------------------------
    def _firma_prorrateo(self):
        """Lo que el detalle mensual debería contener (insumo, departamento, mes, importe) según los importes y el reparto actuales."""
        self.ensure_one()
        reparto = self.reparto_ids.sorted('id')
        firma = set()
        for ins in self.insumo_ids:
            for mes, importe_mes in enumerate(prorratear_anual(ins.importe_anual), 1):
                for rep, parte in zip(reparto, repartir(importe_mes, reparto.mapped('porcentaje'))):
                    firma.add((ins.id, rep.department_id.id, '%02d' % mes, round(parte, 2)))
        return firma

    def _firma_lineas(self):
        return {(l.insumo_line_id.id, l.department_id.id, l.mes, round(l.importe, 2)) for l in self.linea_ids}

    def _validar_para_prorratear(self):
        for rec in self:
            if not rec.insumo_ids:
                raise UserError(_('Capture o importe los insumos del presupuesto con su importe anual.'))
            if not rec.reparto_ids:
                raise UserError(_('Capture el reparto por departamento (pestaña "Reparto por departamento").'))
            if float_compare(rec.porcentaje_total, 100.0, precision_digits=2):
                raise UserError(_('El reparto por departamento debe sumar 100 %% (hoy suma %s %%).') % round(rec.porcentaje_total, 2))

    def _exigir_borrador(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('El presupuesto %s ya no está en Borrador: no se puede modificar.') % rec.name)

    def write(self, vals):
        if not es_sistema(self.env):
            if CAMPOS_FLUJO & set(vals):
                raise UserError(_('El estado del presupuesto solo cambia con sus botones (Enviar a revisión, Aprobar, Regresar a Borrador).'))
            if set(vals) - {'notas', 'message_main_attachment_id'}:
                self._exigir_borrador()
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not es_sistema(self.env) and any(CAMPOS_FLUJO & set(v) and v.get('state', 'draft') != 'draft' for v in vals_list):
            raise UserError(_('Un presupuesto nuevo empieza en Borrador.'))
        return super().create([{k: v for k, v in vals.items() if k not in CAMPOS_FLUJO or es_sistema(self.env)} for vals in vals_list])

    def unlink(self):
        self._exigir_borrador()
        return super().unlink()

    # --- flujo --------------------------------------------------------------------------------------------------------------------
    def action_prorratear(self):
        exigir_nivel(self.env, NIVEL_4, 'prorratear el Presupuesto Administrativo')
        self._exigir_borrador()
        self._validar_para_prorratear()
        Linea = self.env['gestion.presupuesto.admin.linea'].with_context(**{SISTEMA: _TOKEN})
        for rec in self:
            rec.linea_ids.with_context(**{SISTEMA: _TOKEN}).unlink()
            reparto = rec.reparto_ids.sorted('id')
            vals = []
            for ins in rec.insumo_ids:
                for mes, importe_mes in enumerate(prorratear_anual(ins.importe_anual), 1):
                    for rep, parte in zip(reparto, repartir(importe_mes, reparto.mapped('porcentaje'))):
                        vals.append({'presupuesto_id': rec.id, 'insumo_line_id': ins.id, 'department_id': rep.department_id.id,
                                     'mes': '%02d' % mes, 'importe': parte})
            Linea.create(vals)
            rec._message_log(body=_('Prorrateo mensual generado: %(n)s renglones (%(i)s insumos × 12 meses × %(d)s departamentos).',
                                    n=len(vals), i=len(rec.insumo_ids), d=len(reparto)))
        return True

    def action_enviar(self):
        exigir_nivel(self.env, NIVEL_4, 'enviar a revisión el Presupuesto Administrativo')
        self._exigir_borrador()
        self._validar_para_prorratear()
        for rec in self:
            if not rec.prorrateo_vigente:
                raise UserError(_('El detalle mensual no corresponde a los importes o al reparto actuales: presione "Prorratear" antes de enviar.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'in_revision', 'envio_id': self.env.uid})
        return True

    def action_aprobar(self):
        exigir_nivel(self.env, NIVEL_1, 'aprobar (congelar) el Presupuesto Administrativo')
        for rec in self:
            if rec.state != 'in_revision':
                raise UserError(_('Solo se aprueba un presupuesto En revisión.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'approved', 'aprobo_id': self.env.uid, 'fecha_aprobacion': fields.Datetime.now()})
        return True

    def action_regresar_borrador(self):
        exigir_nivel(self.env, NIVEL_1, 'regresar a Borrador el Presupuesto Administrativo')
        for rec in self:
            if rec.state != 'in_revision':
                raise UserError(_('Solo un presupuesto En revisión regresa a Borrador; el aprobado queda congelado.'))
            rec.with_context(**{SISTEMA: _TOKEN}).write({'state': 'draft'})
        return True

    def action_importar(self):
        self.ensure_one()
        self._exigir_borrador()
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.importar', 'view_mode': 'form', 'target': 'new',
                'name': _('Importar importes anuales'), 'context': {'default_presupuesto_id': self.id}}

    def action_ver_detalle(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.presupuesto.admin.linea', 'name': _('Detalle mensual: %s') % self.name,
                'view_mode': 'pivot,list,graph', 'domain': [('presupuesto_id', '=', self.id)], 'context': {'search_default_por_mes': 1}}


class _RenglonBloqueado(models.AbstractModel):
    """Renglones de un presupuesto: solo se tocan con el presupuesto en Borrador (el aprobado queda congelado)."""
    _name = 'gestion.presupuesto.admin.renglon'
    _description = 'Renglón de Presupuesto Administrativo (candado)'

    def _exigir_borrador_padre(self, presupuestos):
        if es_sistema(self.env):
            return
        presupuestos._exigir_borrador()

    @api.model_create_multi
    def create(self, vals_list):
        # antes de insertar: con el presupuesto congelado el aviso claro va primero que cualquier error de la base (p. ej. insumo repetido)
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
    _description = 'Importe anual de un insumo del Presupuesto Administrativo'
    _order = 'categoria_insumo_id, product_id'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='presupuesto_id.currency_id')
    product_id = fields.Many2one('product.template', string='Insumo', required=True, domain=[('presupuesto_administrativo', '=', True)])
    codigo = fields.Char(related='product_id.default_code', string='Código')
    categoria_insumo_id = fields.Many2one(related='product_id.categoria_insumo_id', string='Grupo', store=True)
    tipo_insumo_id = fields.Many2one(related='product_id.tipo_insumo_id', string='Tipo de gasto', store=True)
    base_presupuesto = fields.Selection([('H', 'Histórico'), ('P', 'Base cero')], string='H/P',
        help='Informativo: H = con base en el histórico; P = base cero.')
    importe_anual = fields.Monetary(string='Importe anual', required=True)
    importe_mensual = fields.Monetary(string='Mensual (ene-nov)', compute='_compute_importe_mensual')

    _sql_constraints = [('insumo_uniq', 'unique(presupuesto_id, product_id)', 'El insumo ya está en este presupuesto.')]

    @api.depends('importe_anual')
    def _compute_importe_mensual(self):
        for rec in self:
            rec.importe_mensual = prorratear_anual(rec.importe_anual)[0]

    @api.constrains('importe_anual', 'product_id')
    def _check_importe(self):
        for rec in self:
            if rec.importe_anual < 0:
                raise ValidationError(_('El importe anual de %s no puede ser negativo.') % rec.product_id.display_name)
            if not rec.product_id.presupuesto_administrativo:
                raise ValidationError(_('%s no es un insumo del Presupuesto Administrativo.') % rec.product_id.display_name)


class PresupuestoAdminReparto(models.Model):
    _name = 'gestion.presupuesto.admin.reparto'
    _inherit = ['gestion.presupuesto.admin.renglon']
    _description = 'Reparto del Presupuesto Administrativo por departamento'
    _order = 'porcentaje desc, id'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='presupuesto_id.company_id')
    department_id = fields.Many2one('hr.department', string='Departamento', required=True,
        domain="[('company_id', 'in', [company_id, False])]")
    porcentaje = fields.Float(string='%', required=True, digits=(5, 2))

    _sql_constraints = [('departamento_uniq', 'unique(presupuesto_id, department_id)', 'El departamento ya está en el reparto.')]

    @api.constrains('department_id', 'presupuesto_id')
    def _check_empresa_departamento(self):
        for rec in self:
            if rec.department_id.company_id and rec.department_id.company_id != rec.presupuesto_id.company_id:
                raise ValidationError(_('El departamento %s es de otra empresa que el presupuesto.') % rec.department_id.display_name)

    @api.constrains('porcentaje')
    def _check_porcentaje(self):
        for rec in self:
            if not 0 < rec.porcentaje <= 100:
                raise ValidationError(_('El porcentaje de %s debe ser mayor a 0 y hasta 100.') % rec.department_id.display_name)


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
    insumo_line_id = fields.Many2one('gestion.presupuesto.admin.insumo', string='Renglón anual', required=True, ondelete='cascade')
    product_id = fields.Many2one(related='insumo_line_id.product_id', string='Insumo', store=True)
    categoria_insumo_id = fields.Many2one(related='insumo_line_id.categoria_insumo_id', string='Grupo', store=True)
    tipo_insumo_id = fields.Many2one(related='insumo_line_id.tipo_insumo_id', string='Tipo de gasto', store=True)
    department_id = fields.Many2one('hr.department', string='Departamento', required=True)
    mes = fields.Selection(MESES, string='Mes', required=True)
    importe = fields.Monetary(string='Importe', readonly=True)

    _sql_constraints = [('detalle_uniq', 'unique(insumo_line_id, department_id, mes)', 'El detalle mensual ya existe.')]

    def _exigir_borrador_padre(self, presupuestos):
        # el detalle mensual solo lo genera "Prorratear"; a mano no se captura ni se corrige
        if not es_sistema(self.env):
            raise UserError(_('El detalle mensual se genera con el botón "Prorratear"; no se captura a mano.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._exigir_borrador_padre(None)   # antes de insertar: el aviso claro va primero que cualquier error de la base
        return super().create(vals_list)
