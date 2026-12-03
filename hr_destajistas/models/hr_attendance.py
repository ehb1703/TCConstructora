# -*- coding: utf-8 -*-
# T0140 R5: al capturar o corregir a mano la asistencia de un destajista, la obra se propone con la obra que tiene asignada.
from odoo import api, models


class HrAttendanceDestajista(models.Model):
    _inherit = 'hr.attendance'

    @api.onchange('employee_id')
    def _onchange_employee_obra_destajista(self):
        emp = self.employee_id.sudo()
        if emp.tipo_personal == 'destajista' and emp.destajo_obra_id and not self.project_id:
            self.project_id = emp.destajo_obra_id
