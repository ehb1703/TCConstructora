# -*- coding: utf-8 -*-
# T0145 (a): el umbral de aprobación de Dirección (regla 5 de T0135) deja de ser un monto fijo: es un parámetro por empresa en Compras > Ajustes. 
# Separado del monto nativo "Aprobación de la orden de compra" (en pruebas está en un paso / $5,000 de fábrica: si la regla lo leyera, el umbral bajaría de 
# $100,000 a $5,000 sin que nadie lo decidiera).
from odoo import api, fields, models, _

class ResCompany(models.Model):
    _inherit = 'res.company'

    umbral_aprobacion_direccion = fields.Monetary(string='Monto que requiere aprobación de Dirección', currency_field='currency_id',
        default=100000.0, help='Las órdenes de compra de este monto o más requieren la casilla "Aprobado por Dirección" para emitirse.')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    umbral_aprobacion_direccion = fields.Monetary(related='company_id.umbral_aprobacion_direccion', readonly=False,
        currency_field='company_currency_id')
