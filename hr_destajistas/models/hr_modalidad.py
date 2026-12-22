# -*- coding: utf-8 -*-
# T0140 R6: historial de modalidades laborales (Empleado / Destajista) de una misma persona, sin duplicar su ficha.
# Cada periodo queda con su fecha de inicio, fin y número de checador; el cambio lo hace el asistente "Cambiar modalidad".
from datetime import date
from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .hr_employee import TIPOS_PERSONAL


class HrModalidadLaboral(models.Model):
    _name = 'hr.modalidad.laboral'
    _description = 'Historial de modalidades laborales (Empleado / Destajista)'
    _order = 'fecha_inicio desc, id desc'

    employee_id = fields.Many2one('hr.employee', string='Persona', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one('res.partner', string='Contacto', related='employee_id.work_contact_id', store=True)
    tipo_personal = fields.Selection(TIPOS_PERSONAL, string='Modalidad', required=True)
    fecha_inicio = fields.Date(string='Fecha de inicio', required=True)
    fecha_fin = fields.Date(string='Fecha de término')
    numero = fields.Char(string='Número de checador', help='Número con el que checó en este periodo (serie D para destajistas).')
    motivo = fields.Text(string='Motivo del cambio')
    # T0140 (ajuste 18-dic-2026): obra y horario con que inició el periodo (el horario no tiene historial en otro lado)
    project_id = fields.Many2one('project.project', string='Obra asignada')
    resource_calendar_id = fields.Many2one('resource.calendar', string='Horario')
    estado = fields.Selection([('vigente', 'Vigente'), ('concluido', 'Concluido')], string='Estado', compute='_compute_estado')

    @api.depends('fecha_inicio', 'fecha_fin')
    def _compute_estado(self):
        hoy = date.today()
        for rec in self:
            rec.estado = 'vigente' if rec.fecha_inicio <= hoy and (not rec.fecha_fin or rec.fecha_fin >= hoy) else 'concluido'

    @api.ondelete(at_uninstall=False)
    def _unlink_nunca(self):
        if not self.env.su:
            raise UserError(_('El historial de modalidades no se elimina: conserva la trazabilidad de cada periodo laboral.'))
