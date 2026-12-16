# -*- coding: utf-8 -*-
import re
from datetime import date
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.addons.hr_extra.models.hr_employee import _encargado_nomina_extra_domain

TIPOS_PERSONAL = [('empleado', 'Empleado'), ('destajista', 'Destajista')]
CURP = re.compile(r'^[A-Z][AEIOUX][A-Z]{2}\d{6}[HM][A-Z]{5}[A-Z0-9]\d$')
NSS = re.compile(r'^\d{11}$')
# T0140 R4: estándar acordado con TC, todo texto capturado del destajista en mayúsculas
CAMPOS_MAYUSCULAS = ('name', 'legal_name', 'l10n_mx_curp', 'destajo_curp')


def _mayusculas(vals):
    for campo in CAMPOS_MAYUSCULAS:
        if isinstance(vals.get(campo), str):
            vals[campo] = vals[campo].strip().upper()
    return vals


class HrEmployeeDestajista(models.Model):
    _inherit = 'hr.employee'

    tipo_personal = fields.Selection(TIPOS_PERSONAL, string='Tipo de personal', default='empleado', required=True, index=True, tracking=True,
        help='Los destajistas están separados del padrón de empleados y no participan en la nómina.')
    destajo_residente_id = fields.Many2one('hr.employee', string='Residente responsable', tracking=True,
        help='Residente de la obra al que reporta el destajista.')
    destajo_obra_id = fields.Many2one('project.project', string='Obra asignada', compute='_compute_destajo_obra', store=True)
    destajo_obra_direccion = fields.Char(string='Dirección de la obra', compute='_compute_destajo_obra_direccion')
    # Datos del destajista sin el candado de RRHH de los campos nativos: el grupo Destajistas los captura y consulta solo en destajistas.
    # Hallazgo e2e 8-dic-2026: se leen con sudo, así que SIN 'groups' cualquier usuario interno veía CURP/NSS/cuenta por URL o consulta.
    # Ahora solo RH y Destajistas (igual que los campos nativos l10n_mx_curp / ssnid / bank_account_id).
    destajo_numero = fields.Char(string='Número de checador', compute='_compute_destajo_datos')
    destajo_curp = fields.Char(string='CURP', compute='_compute_destajo_datos', inverse='_inverse_destajo_curp', groups='hr.group_hr_user,hr_destajistas.group_destajistas')
    destajo_nss = fields.Char(string='NSS', compute='_compute_destajo_datos', inverse='_inverse_destajo_nss', groups='hr.group_hr_user,hr_destajistas.group_destajistas')
    destajo_cuenta_id = fields.Many2one('res.partner.bank', string='Cuenta bancaria', compute='_compute_destajo_datos', inverse='_inverse_destajo_cuenta',
        groups='hr.group_hr_user,hr_destajistas.group_destajistas')
    # T0140 R6: periodos como empleado o destajista de la misma persona (misma ficha, sin duplicar)
    modalidad_ids = fields.One2many('hr.modalidad.laboral', 'employee_id', string='Historial de modalidades')

    @api.depends('obra_ids.project_id', 'obra_ids.fecha_inicio', 'obra_ids.fecha_fin')
    def _compute_destajo_obra(self):
        """Misma vigencia que hr_extra (_compute_current_project) y mismo desempate que la checada (fecha_inicio DESC, id DESC): si se cambia de obra el mismo 
            día del alta, gana la asignación más reciente """
        hoy = date.today()
        for emp in self:
            vigentes = emp.obra_ids.filtered(lambda o: o.project_id and o.project_id.active and o.fecha_inicio and o.fecha_inicio <= hoy
                                             and (not o.fecha_fin or hoy <= o.fecha_fin))
            buscar = vigentes or emp.obra_ids.filtered(lambda o: o.project_id and o.project_id.active)
            if vigentes:
                emp.destajo_obra_id = buscar.sorted(lambda o: (o.fecha_inicio, o.id), reverse=True)[:1].project_id if buscar else False
            else:
                emp.destajo_obra_id = buscar.sorted(lambda o: (o.id), reverse=True)[:1].project_id if buscar else False

    @api.depends('destajo_obra_id')
    def _compute_destajo_obra_direccion(self):
        for emp in self:
            emp.destajo_obra_direccion = emp.destajo_obra_id.sudo()._direccion_obra() if emp.destajo_obra_id else False

    def _compute_destajo_datos(self):
        for emp, priv in zip(self, self.sudo()):
            emp.destajo_numero = priv.registration_number
            emp.destajo_curp = priv.l10n_mx_curp
            emp.destajo_nss = priv.ssnid
            emp.destajo_cuenta_id = priv.bank_account_id

    def _inverse_destajo_curp(self):
        self.check_access('write')
        for emp in self:
            emp.sudo().l10n_mx_curp = (emp.destajo_curp or '').strip().upper() or False

    def _inverse_destajo_nss(self):
        self.check_access('write')
        for emp in self:
            emp.sudo().ssnid = (emp.destajo_nss or '').strip() or False

    def _inverse_destajo_cuenta(self):
        self.check_access('write')
        for emp in self:
            emp.sudo().bank_account_id = emp.destajo_cuenta_id

    @api.model_create_multi
    def create(self, vals_list):
        for v in vals_list:
            if v.get('tipo_personal') == 'destajista':
                _mayusculas(v)
        registros = self._create_por_tipo(vals_list)
        # T0140 R6: cada persona nace con su primer periodo en el historial de modalidades
        self.env['hr.modalidad.laboral'].sudo().create([{'employee_id': e.id, 'tipo_personal': e.tipo_personal, 'fecha_inicio': date.today(),
                                                         'numero': e.sudo().registration_number} for e in registros])
        return registros

    def write(self, vals):
        if any(e.tipo_personal == 'destajista' for e in self) or vals.get('tipo_personal') == 'destajista':
            _mayusculas(vals)
        return super().write(vals)

    def _create_por_tipo(self, vals_list):
        destajistas = [v for v in vals_list if v.get('tipo_personal') == 'destajista']
        if destajistas and len(destajistas) != len(vals_list):
            return self._create_por_tipo(destajistas) | self._create_por_tipo([v for v in vals_list if v.get('tipo_personal') != 'destajista'])
        if destajistas:
            # Tipo de empleado "Contratista": Odoo solo lleva historial de contratos para Empleado/Estudiante/Becario, así los
            # destajistas no salen en la advertencia "Empleados sin contratos en curso" ni en la plantilla laboral de Nómina
            for v in destajistas:
                v.setdefault('employee_type', 'contractor')
            # hr_extra numera con 'numemployee'; con este contexto la secuencia entrega la serie D0001
            registros = super(HrEmployeeDestajista, self.with_context(alta_destajista=True)).create(vals_list)
            for emp in registros.sudo().filtered(lambda e: not e.registration_number):
                numero = self.env['ir.sequence'].sudo().next_by_code('hr.destajista')
                emp.write({'registration_number': numero, 'identification_id': numero})
            return registros.with_env(self.env)
        return super().create(vals_list)

    @api.constrains('tipo_personal', 'l10n_mx_curp', 'ssnid', 'image_1920', 'bank_account_id', 'destajo_residente_id')
    def _check_destajista(self):
        for emp in self.sudo().filtered(lambda e: e.tipo_personal == 'destajista'):
            faltan = [n for n, v in ((_('CURP'), emp.l10n_mx_curp), (_('NSS'), emp.ssnid), (_('Fotografía'), emp.image_1920),
                                     (_('Cuenta bancaria'), emp.bank_account_id), (_('Residente responsable'), emp.destajo_residente_id)) if not v]
            if faltan:
                raise ValidationError(_('Al destajista %(n)s le falta: %(f)s.', n=emp.name, f=', '.join(faltan)))
            if not CURP.match(emp.l10n_mx_curp or ''):
                raise ValidationError(_('La CURP %(c)s de %(n)s no tiene el formato oficial (18 caracteres).', c=emp.l10n_mx_curp, n=emp.name))
            if not NSS.match(emp.ssnid or ''):
                raise ValidationError(_('El NSS de %s debe tener 11 dígitos.', emp.name))
            if emp.contract_ids.filtered(lambda c: c.state in ('draft', 'open')):
                raise ValidationError(_('%s tiene un contrato en curso: un destajista no lleva contrato ni participa en la nómina. '
                                        'Use "Cambiar modalidad" para cerrarlo.', emp.name))

    @api.constrains('l10n_mx_curp', 'ssnid')
    def _check_curp_nss_unicos(self):
        """T0140 R6: una persona = una ficha. La CURP y el NSS no se repiten entre empleados ni destajistas activos. Solo se revisa al
        capturarlos o cambiarlos: los repetidos que ya existían (9 CURP y 12 NSS en pruebas) no impiden guardar otros datos de la ficha."""
        for emp in self.sudo().filtered('active'):
            for campo, etiqueta in (('l10n_mx_curp', _('La CURP')), ('ssnid', _('El NSS'))):
                valor = (emp[campo] or '').strip()
                if not valor:
                    continue
                otro = self.sudo().search([('id', '!=', emp.id), (campo, '=', valor), ('active', '=', True)], limit=1)
                if otro:
                    raise ValidationError(_('%(e)s %(v)s ya pertenece a %(o)s (%(t)s). Una persona tiene una sola ficha: si cambia de '
                                            'empleado a destajista o al revés, use "Cambiar modalidad" en su ficha.', e=etiqueta, v=valor,
                                            o=otro.name, t=dict(TIPOS_PERSONAL)[otro.tipo_personal]))

    def _search(self, domain, offset=0, limit=None, order=None):
        # hr_extra limita la búsqueda de empleados según el "Encargado de nómina" del usuario, incluso con sudo. Los destajistas no son
        # de nómina: siempre quedan visibles (los acotan sus reglas de acceso). Sin esto, un usuario de RRHH sin encargado asignado
        # no los ve y el alta falla al crear las hojas de horas de días festivos. Mismas excepciones que hr_extra; para los empleados
        # la restricción queda idéntica.
        crm = ('crm.lead', 'crm.junta.line', 'crm.propuesta.tecnica.revision', 'crm.propuesta.economica.revision')
        por_id = domain and len(domain) == 1 and isinstance(domain[0], (list, tuple)) and domain[0][0] == 'id' and domain[0][1] in ('=', 'in')
        if self.env.user.login == 'admin' or self._context.get('special_display') or por_id \
                or self._context.get('active_model') in crm or self._context.get('default_model') in crm:
            return super()._search(domain, offset=offset, limit=limit, order=order)
        extra = _encargado_nomina_extra_domain(self.env, 'self')
        if len(extra) != 1:
            return super()._search(domain, offset=offset, limit=limit, order=order)
        dominio = list(domain) + ['|', ('tipo_personal', '=', 'destajista')] + extra
        return super(HrEmployeeDestajista, self.with_context(special_display=True))._search(dominio, offset=offset, limit=limit, order=order)

    destajo_asistencias_count = fields.Integer(string='Asistencias', compute='_compute_destajo_consultas')
    destajo_pagos_count = fields.Integer(string='Pagos de destajo', compute='_compute_destajo_consultas')

    def _compute_destajo_consultas(self):
        for emp in self:
            emp.destajo_asistencias_count = self.env['hr.attendance'].sudo().search_count([('employee_id', '=', emp.id)])
            emp.destajo_pagos_count = self.env['requisition.destajo'].sudo().search_count(
                [('partner_id', '=', emp.sudo().work_contact_id.id)]) if emp.sudo().work_contact_id else 0

    def action_destajo_asistencias(self):
        self.ensure_one()
        accion = self.env['ir.actions.act_window']._for_xml_id('hr_destajistas.action_destajistas_asistencias')
        accion['domain'] = [('employee_id', '=', self.id)]
        return accion

    def action_destajo_pagos(self):
        self.ensure_one()
        accion = self.env['ir.actions.act_window']._for_xml_id('hr_destajistas.action_destajistas_pagos')
        accion['domain'] = [('partner_id', '=', self.sudo().work_contact_id.id)]
        return accion

    def _thread_to_store(self, store, /, *, fields=None, request_list=None):
        # Hallazgo en pantalla (T0140, preexistente de T0134): el chatter de la ficha pide las actividades y en Empleados ese campo es solo
        # de RH; el grupo Destajistas (Administración, sin RH) no podía abrir la ficha de un destajista. Sin RH no se piden actividades.
        if request_list and 'activities' in request_list and not self.env.user.has_group('hr.group_hr_user'):
            request_list = [r for r in request_list if r != 'activities']
        return super()._thread_to_store(store, fields=fields, request_list=request_list)

    def get_employee_data_for_api(self):
        datos = super().get_employee_data_for_api()
        datos['personnel_type'] = self.tipo_personal
        if self.tipo_personal == 'destajista':
            datos['supervisor'] = self.destajo_residente_id.name or ''
        return datos


class ProjectProjectDestajista(models.Model):
    _inherit = 'project.project'

    def _direccion_obra(self):
        self.ensure_one()
        partes = [self.street, self.between_streets and _('entre %s', self.between_streets), self.col, self.zip and _('C.P. %s', self.zip),
                  self.city_id.municipio, self.state_id.name]
        return ', '.join(p for p in partes if p) or False

    def _residente_obra(self):
        """T0140 R1-R3: primero la lista 'Residentes' del proyecto; si está vacía (85 de 89 obras en pruebas), el empleado con puesto de
        residente asignado y vigente a la obra en su pestaña 'Obras' (hr.employee.obra), como Armando en ANDADOR NUEVA GALICIA."""
        self.ensure_one()
        residente = self.sudo().resident_ids.filtered(lambda r: r.active and r.resident_id)[:1].resident_id
        if residente:
            return residente
        hoy = date.today()
        asignaciones = self.env['hr.employee.obra'].sudo().search([
            ('project_id', '=', self.id), ('employee_id.active', '=', True), ('employee_id.tipo_personal', '=', 'empleado'),
            ('employee_id.job_id.name', 'ilike', 'RESIDENTE'), ('employee_id.job_id.name', 'not ilike', 'AUXILIAR'),
            ('employee_id.job_id.name', 'not ilike', 'AYUDANTE'), ('fecha_inicio', '<=', hoy),
            '|', ('fecha_fin', '=', False), ('fecha_fin', '>=', hoy)], order='fecha_inicio desc, id desc', limit=1)
        return asignaciones.employee_id
