# -*- coding: utf-8 -*-
from odoo import api, models

MODELOS = ('requisition.materials', 'purchase.order')
# Archivos que Odoo genera al imprimir o enviar la orden: no son facturas del proveedor
PREFIJOS_REPORTE = ('Orden de compra', 'Solicitud de cotización', 'Purchase Order', 'Request for Quotation')


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    @api.model_create_multi
    def create(self, vals_list):
        adjuntos = super().create(vals_list)
        if not self.env.context.get('expediente_no_archivar'):
            adjuntos._expediente_archivar()
        return adjuntos

    def write(self, vals):
        res = super().write(vals)
        # el compositor de correo y el chatter crean el adjunto y luego lo ligan al registro
        if ('res_model' in vals or 'res_id' in vals) and not self.env.context.get('expediente_no_archivar'):
            self._expediente_archivar()
        return res

    def _expediente_archivar(self):
        """Sección 5, reglas de archivado automático 1 y 3 (la 2, estimaciones, no aplica: el sistema no tiene módulo de estimaciones)."""
        E = self.env['expediente.digital'].sudo()
        frente_vacio = self.env['account.analytic.account']
        for adjunto in self.sudo().filtered(lambda a: a.res_model in MODELOS and a.res_id and not a.res_field):
            registro = self.env[adjunto.res_model].sudo().browse(adjunto.res_id).exists()
            if not registro or not registro.project_id or not registro.project_id.account_id:
                continue
            if adjunto.res_model == 'requisition.materials':
                # 1. Requisición marcada como Extraordinario -> 03. Control Técnico y Presupuestal con la etiqueta Extraordinario
                if registro.x_tipo_requerimiento != 'extraordinario':
                    continue
                lineas = registro.line_ids.filtered(lambda l: l.x_tipo_requerimiento == 'extraordinario')
                for frente in (lineas.mapped('x_frente_id') or [frente_vacio]):
                    E.archivar(adjunto, registro.project_id, frente, '03', ['expediente_digital_obra.tag_insumo_extraordinario'])
            else:
                # 3. Facturas XML y PDF de proveedores adjuntas a Órdenes de Compra confirmadas -> 07. Comprobantes Fiscales
                if registro.state not in ('purchase', 'done') or not self._expediente_es_comprobante(adjunto, registro):
                    continue
                for frente in (registro.order_line.mapped('x_frente_id') or [frente_vacio]):
                    E.archivar(adjunto, registro.project_id, frente, '07')

    @api.model
    def _expediente_es_comprobante(self, adjunto, orden):
        nombre = (adjunto.name or '').strip()
        es_xml_pdf = (adjunto.mimetype or '') in ('application/pdf', 'application/xml', 'text/xml') or nombre.lower().endswith(('.pdf', '.xml'))
        return es_xml_pdf and not nombre.startswith(PREFIJOS_REPORTE) and orden.name not in nombre
