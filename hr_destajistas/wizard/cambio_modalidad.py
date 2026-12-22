# -*- coding: utf-8 -*-
# T0140 R6: cambio de Empleado a Destajista y viceversa sobre la MISMA ficha (decisión de TC, 3-dic-2026): se cierra el periodo vigente un
# día antes de la fecha de cambio, se abre el nuevo con su número de checador y queda nota en la ficha. Asistencias, pagos y nóminas pasadas
# siguen ligados a la misma persona.
from datetime import timedelta
from markupsafe import Markup
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from ..models.hr_employee import TIPOS_PERSONAL

GRUPOS = ('hr.group_hr_user', 'hr_destajistas.group_destajistas')


class HrCambioModalidad(models.TransientModel):
    _name = 'hr.cambio.modalidad'
    _description = 'Cambiar modalidad laboral (Empleado / Destajista)'

    employee_id = fields.Many2one('hr.employee', string='Persona', required=True, readonly=True)
    tipo_actual = fields.Selection(TIPOS_PERSONAL, string='Modalidad actual', compute='_compute_tipos')
    tipo_nuevo = fields.Selection(TIPOS_PERSONAL, string='Nueva modalidad', compute='_compute_tipos')
    fecha_cambio = fields.Date(string='Fecha efectiva del cambio', required=True, default=fields.Date.context_today)
    motivo = fields.Text(string='Motivo del cambio', required=True)
    residente_id = fields.Many2one('hr.employee', string='Residente responsable', domain=[('tipo_personal', '=', 'empleado')],
        help='Obligatorio al pasar a destajista: residente de la obra al que reportará.')
    contratos_en_curso = fields.Integer(string='Contratos en curso', compute='_compute_tipos')
    # T0140 (ajuste 18-dic-2026): obra asignada y horario también al cambiar de modalidad
    obra_id = fields.Many2one('project.project', string='Obra asignada', domain=[('active', '=', True)],
        help='Obligatoria al pasar a destajista. Si cambia, la asignación vigente concluye un día antes y se abre la nueva.')
    horario_id = fields.Many2one('resource.calendar', string='Horario',
        help='Horario de trabajo con el que checará en la nueva modalidad.')

    @api.depends('employee_id')
    def _compute_tipos(self):
        for wiz in self:
            emp = wiz.employee_id.sudo()
            wiz.tipo_actual = emp.tipo_personal
            wiz.tipo_nuevo = 'empleado' if emp.tipo_personal == 'destajista' else 'destajista'
            wiz.contratos_en_curso = len(emp.contract_ids.filtered(lambda c: c.state in ('draft', 'open')))

    @api.onchange('employee_id')
    def _onchange_employee(self):
        emp = self.employee_id.sudo()
        if emp and emp.tipo_personal == 'empleado' and not self.residente_id:   # propone, no pisa lo ya elegido
            obra = emp.obra_ids.sorted(lambda o: (o.fecha_inicio or fields.Date.today(), o.id), reverse=True)[:1].project_id
            propuesto = emp.destajo_residente_id or (obra and obra._residente_obra())
            self.residente_id = propuesto if propuesto != emp else False   # nadie se reporta a sí mismo (p. ej. el residente de la obra)
        if emp:   # propone la obra vigente y el horario actual
            if not self.obra_id:
                self.obra_id = emp.obra_ids.filtered(lambda o: not o.fecha_fin)[:1].project_id
            if not self.horario_id:
                self.horario_id = emp.resource_calendar_id

    @api.onchange('obra_id')
    def _onchange_obra(self):
        if self.obra_id and self.tipo_nuevo == 'destajista' and not self.residente_id:   # propone, no pisa lo ya elegido
            propuesto = self.obra_id._residente_obra()
            self.residente_id = propuesto if propuesto != self.employee_id else False

    @api.onchange('motivo')
    def _onchange_motivo(self):
        if self.motivo:
            self.motivo = self.motivo.upper()   # T0140 R4

    def action_aplicar(self):
        self.ensure_one()
        if not any(self.env.user.has_group(g) for g in GRUPOS):
            raise UserError(_('Solo Recursos Humanos o el grupo Destajistas pueden cambiar la modalidad de una persona.'))
        emp = self.employee_id.sudo()
        fecha = self.fecha_cambio
        # se fijan ANTES de escribir en la ficha: tipo_nuevo/tipo_actual se calculan de la ficha y cambiarían a media operación
        tipo_nuevo, tipo_actual = self.tipo_nuevo, self.tipo_actual
        vigente = emp.modalidad_ids.filtered(lambda m: not m.fecha_fin)[:1]
        if vigente and fecha <= vigente.fecha_inicio:
            raise UserError(_('La fecha del cambio debe ser posterior al inicio del periodo vigente (%s).', vigente.fecha_inicio))
        if tipo_nuevo == 'destajista' and not self.residente_id:
            raise UserError(_('Elija el residente responsable: un destajista siempre reporta a un residente de obra.'))
        if self.residente_id == self.employee_id:
            raise UserError(_('%s no puede ser su propio residente responsable: elija al residente al que reportará.') % emp.name)
        if tipo_nuevo == 'destajista' and not self.obra_id:
            raise UserError(_('Elija la obra asignada: un destajista siempre trabaja en una obra.'))
        if not self.horario_id:
            raise UserError(_('Elija el horario con el que %s checará en la nueva modalidad.') % emp.name)
        obra_vigente = emp.obra_ids.filtered(lambda o: not o.fecha_fin)[:1]
        cambia_obra = self.obra_id and self.obra_id != obra_vigente.project_id
        if cambia_obra and obra_vigente.fecha_inicio and obra_vigente.fecha_inicio >= fecha:
            raise UserError(_('La asignación vigente a %(o)s inicia el %(f)s: la fecha del cambio debe ser posterior para concluirla.',
                              o=obra_vigente.project_id.name, f=obra_vigente.fecha_inicio))
        motivo = (self.motivo or '').strip().upper()
        numero_anterior = emp.registration_number
        try:
            with self.env.cr.savepoint():
                if vigente:
                    vigente.write({'fecha_fin': fecha - timedelta(days=1)})
                if tipo_nuevo == 'destajista':
                    # el contrato de nómina en curso concluye un día antes; uno que aún no empezaba se cancela
                    for contrato in emp.contract_ids.filtered(lambda c: c.state in ('draft', 'open')):
                        if contrato.date_start and contrato.date_start >= fecha:
                            contrato.write({'state': 'cancel'})
                        else:
                            contrato.write({'date_end': fecha - timedelta(days=1), 'state': 'close'})
                    numero = self.env['ir.sequence'].next_by_code('hr.destajista')
                    emp.write({'tipo_personal': 'destajista', 'employee_type': 'contractor', 'destajo_residente_id': self.residente_id.id,
                               'registration_number': numero, 'identification_id': numero})
                    if emp.work_contact_id:
                        emp.work_contact_id.es_destajista = True
                else:
                    numero = self.env['ir.sequence'].next_by_code('numemployee')
                    emp.write({'tipo_personal': 'empleado', 'employee_type': 'employee', 'registration_number': numero, 'identification_id': numero})
                    if emp.work_contact_id:
                        emp.work_contact_id.es_destajista = False
                # T0140: horario y obra asignada (si la obra no cambia se conserva la asignación y su salario por hora)
                emp.write({'resource_calendar_id': self.horario_id.id})
                if cambia_obra:
                    if obra_vigente:
                        obra_vigente.write({'fecha_fin': fecha - timedelta(days=1)})
                    self.env['hr.employee.obra'].sudo().create({'employee_id': emp.id, 'project_id': self.obra_id.id, 'fecha_inicio': fecha})
                self.env['hr.modalidad.laboral'].sudo().create({'employee_id': emp.id, 'tipo_personal': tipo_nuevo, 'fecha_inicio': fecha,
                                                                'numero': numero, 'motivo': motivo,
                                                                'project_id': (self.obra_id or obra_vigente.project_id).id,
                                                                'resource_calendar_id': self.horario_id.id})
        except ValidationError as e:
            raise UserError(_('No se pudo cambiar la modalidad de %(n)s: %(m)s', n=emp.name, m=e.args[0] if e.args else e))
        etiquetas = dict(TIPOS_PERSONAL)
        emp.message_post(body=Markup(_('<b>Cambio de modalidad</b><br/>De %(a)s (núm. %(na)s) a <b>%(b)s</b> (núm. %(nb)s)<br/>'
                                      'Fecha efectiva: %(f)s<br/>Obra: %(o)s · Horario: %(h)s<br/>Motivo: %(m)s')) % {
            'o': (self.obra_id or emp.obra_ids.filtered(lambda o: not o.fecha_fin)[:1].project_id).name or '-', 'h': self.horario_id.name,
            'a': etiquetas[tipo_actual], 'na': numero_anterior or '-', 'b': etiquetas[tipo_nuevo], 'nb': numero,
            'f': fecha.strftime('%d/%m/%Y'), 'm': motivo})
        return {'type': 'ir.actions.act_window_close'}
