# -*- coding: utf-8 -*-
from odoo import models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    def _expediente_es_de_obra(self):
        return bool(self.project_id and self.project_id.account_id)

    def _crear_carpeta_documentos(self):
        """Depuración T0136: la carpeta COMPRAS/<orden>/FACTURAS (project_extra, T0083/T0106) queda solo para órdenes sin obra.
        Los comprobantes de las órdenes de obra se archivan en el expediente digital (07. Comprobantes Fiscales y Facturación)."""
        sin_obra = self.filtered(lambda o: not o._expediente_es_de_obra())
        if sin_obra:
            return super(PurchaseOrder, sin_obra)._crear_carpeta_documentos()
        return None

    def action_ver_documentos(self):
        """Botón Documentos de la orden. La acción se lee con _for_xml_id: leerla con los permisos del usuario daba 'Error de acceso'
        a los compradores sin el grupo Proyecto / Usuario (también en el código original de project_extra)."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('documents.document_action')
        if self._expediente_es_de_obra():
            frentes = self.order_line.mapped('x_frente_id')
            carpeta = self.env['expediente.digital'].subcarpeta(self.project_id, frentes[:1], '07')
            dominio_carpeta = carpeta.folder_id.folder_id.id if len(frentes) > 1 else carpeta.id
            action['name'] = 'Expediente digital - %s - %s' % (self.project_id.name, self.name)
        else:
            if not self.folder_id:
                self._crear_carpeta_documentos()
            carpeta = self.folder_id
            dominio_carpeta = carpeta.id
            action['name'] = 'Documentos - %s' % (self.name or '')
        action['domain'] = [('folder_id', 'child_of', dominio_carpeta)]
        action['context'] = {'searchpanel_default_folder_id': carpeta.id, 'default_folder_id': carpeta.id,
                             'default_res_model': 'purchase.order', 'default_res_id': self.id}
        return action
