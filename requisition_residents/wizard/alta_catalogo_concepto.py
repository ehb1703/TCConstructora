# -*- coding: utf-8 -*-
# T0137 (ajuste 18-dic-2026): el Concepto Extraordinario de tipo Insumo se aprueba con el MISMO asistente de alta del Catálogo de Insumos
# que se usa en CRM (catalogo_tc): clasificación tipo/categoría/familia, Clave TC consecutiva, detector de duplicados y el código de la
# obra como equivalencia. Así el insumo llega a la orden de compra con su tipo (lo exige el candado por tipo de insumo).
from odoo import api, fields, models, _


class CatalogoAltaWizardConcepto(models.TransientModel):
    _inherit = 'catalogo.alta.wizard'

    concepto_id = fields.Many2one('requisition.request.concept', string='Concepto extraordinario')
    concepto_codigo = fields.Char(related='concepto_id.codigo', string='Código en la obra')
    concepto_descripcion = fields.Char(related='concepto_id.description', string='Descripción en la obra')
    sugerencia_motivo = fields.Char(string='Sugerencia del catálogo', readonly=True)

    @api.model
    def default_get(self, campos):
        res = super().default_get(campos)
        concepto = self.env['requisition.request.concept'].browse(res.get('concepto_id') or self.env.context.get('default_concepto_id'))
        if concepto and not res.get('linea_id'):
            motor = self.env['catalogo.motor']
            res['nombre'] = motor.normalizar(concepto.description)
            if concepto.uom_id:
                res['uom_id'] = concepto.uom_id.id
            categoria, familia = self._sugerir_clasificacion(res['nombre'])
            res.update({'categoria_id': categoria.id, 'familia_id': familia.id})
            # misma cascada que "Conciliar insumos" en CRM: si el insumo ya existe en el catálogo, se propone ligarlo en lugar de duplicarlo
            estado, producto, motivo = motor.buscar(motor.memoria(), concepto.codigo, concepto.description,
                                                    concepto.uom_id.name if concepto.uom_id else '')
            res['sugerencia_motivo'] = motivo
            if producto and producto.clave_insumo:
                res.update({'accion': 'existente', 'existente_id': producto.id})
            elif producto:
                res.update({'accion': 'clasificar', 'sin_clave_id': producto.id})
        return res

    def action_aplicar(self):
        res = super().action_aplicar()
        if not self.concepto_id:
            return res
        if self.accion == 'existente':
            producto = self.existente_id
        elif self.accion == 'clasificar':
            producto = self.sin_clave_id
        else:
            producto = self.env['product.template'].browse(res.get('res_id'))
        self.concepto_id._aprobar_con_insumo(producto)
        return {'type': 'ir.actions.act_window', 'res_model': 'requisition.request.concept', 'res_id': self.concepto_id.id,
                'view_mode': 'form', 'target': 'current'}
