# -*- coding: utf-8 -*-
# Trazabilidad T0135 -> T0136: regla 1 de archivado automático del expediente digital (project_extra). Vive aquí porque el tipo de
# requerimiento de la requisición (Extraordinario) lo agrega la consolidación de compras de este módulo.
from odoo import models


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _expediente_archivar(self):
        super()._expediente_archivar()
        # 1. Requisición marcada como Extraordinario -> 03. Control Técnico y Presupuestal del contrato, con la etiqueta Extraordinario
        E = self.env['expediente.digital'].sudo()
        for adjunto in self.sudo().filtered(lambda a: a.res_model == 'requisition.materials' and a.res_id and not a.res_field):
            requisicion = self.env['requisition.materials'].sudo().browse(adjunto.res_id).exists()
            if requisicion and requisicion.project_id.account_id and requisicion.tipo_requerimiento == 'extraordinario':
                E.archivar(adjunto, requisicion.project_id, '03', ['project_extra.tag_insumo_extraordinario'])
