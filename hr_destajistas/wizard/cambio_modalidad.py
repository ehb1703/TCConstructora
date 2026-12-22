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
            self.residente_id = emp.destajo_residente_id or (obra and obra._residente_obra())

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
        vigente = emp.modalidad_ids.filtered(lambda m: not m.fecha_fin)[:1]
        if vigente and fecha <= vigente.fecha_inicio:
            raise UserError(_('La fecha del cambio debe ser posterior al inicio del periodo vigente (%s).', vigente.fecha_inicio))
        if self.tipo_nuevo == 'destajista' and not self.residente_id:
            raise UserError(_('Elija el residente responsable: un destajista siempre reporta a un residente de obra.'))
        motivo = (self.motivo or '').strip().upper()
        numero_anterior = emp.registration_number
        try:
            with self.env.cr.savepoint():
                if vigente:
                    vigente.write({'fecha_fin': fecha - timedelta(days=1)})
                if self.tipo_nuevo == 'destajista':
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
                self.env['hr.modalidad.laboral'].sudo().create({'employee_id': emp.id, 'tipo_personal': self.tipo_nuevo, 'fecha_inicio': fecha,
                                                                'numero': numero, 'motivo': motivo})
        except ValidationError as e:
            raise UserError(_('No se pudo cambiar la modalidad de %(n)s: %(m)s', n=emp.name, m=e.args[0] if e.args else e))
        etiquetas = dict(TIPOS_PERSONAL)
        emp.message_post(body=Markup(_('<b>Cambio de modalidad</b><br/>De %(a)s (núm. %(na)s) a <b>%(b)s</b> (núm. %(nb)s)<br/>'
                                      'Fecha efectiva: %(f)s<br/>Motivo: %(m)s')) % {
            'a': etiquetas[self.tipo_actual], 'na': numero_anterior or '-', 'b': etiquetas[self.tipo_nuevo], 'nb': numero,
            'f': fecha.strftime('%d/%m/%Y'), 'm': motivo})
        return {'type': 'ir.actions.act_window_close'}
