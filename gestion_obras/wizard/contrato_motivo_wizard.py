# -*- coding: utf-8 -*-
from odoo import fields, models, _
from odoo.exceptions import UserError


class GestionObraContratoMotivoWizard(models.TransientModel):
    """T0152: Cancelar o Regresar a borrador un contrato pide un motivo obligatorio, que queda en el chatter del contrato."""
    _name = 'gestion.obra.contrato.motivo.wizard'
    _description = 'Motivo para cancelar o regresar a borrador un contrato'

    contrato_id = fields.Many2one('gestion.obra.contrato', string='Contrato', required=True, readonly=True, ondelete='cascade')
    destino = fields.Selection([('cancel', 'Cancelar'), ('draft', 'Regresar a borrador')], string='Acción', required=True, readonly=True)
    estado_actual = fields.Selection(related='contrato_id.state', string='Estatus actual')
    motivo = fields.Text(string='Motivo', required=True)

    def action_confirmar(self):
        self.ensure_one()
        if not (self.motivo or '').strip():
            raise UserError(_('Escriba el motivo.'))
        self.contrato_id._cambiar_estado_con_motivo(self.destino, self.motivo.strip())
        return {'type': 'ir.actions.act_window_close'}
