# -*- coding: utf-8 -*-
"""T0135 y T0121 pasan a gestion_obras (indicación de Gaby, 3-dic-2026) y sus campos pierden el prefijo x_.
Si la base ya tenía instalados los módulos sueltos (construction_purchase_consolidation / custom_tc_budget_interceptor), se absorben:
las columnas x_* se renombran (se conservan los datos), sus registros pasan a gestion_obras (mismos ids) y quedan desinstalados."""
from odoo.addons.project_extra.utils_migracion import absorber_modulos

MODULOS = ('construction_purchase_consolidation', 'custom_tc_budget_interceptor')
COLUMNAS = {
    'requisition_materials': {'x_orden_cambio_id': 'orden_cambio_id'},
    'requisition_materials_line': {'x_frente_id': 'frente_id', 'x_tipo_requerimiento': 'tipo_requerimiento', 'x_motivo_tipo': 'motivo_tipo',
                                   'x_motivo_extraordinario': 'motivo_extraordinario', 'x_atendida_anterior': 'atendida_anterior',
                                   'x_pendiente_cotizar': 'pendiente_cotizar', 'x_proyecto_id': 'proyecto_global_id'},
    'purchase_order': {'x_aprobado_direccion': 'aprobado_direccion'},
    'purchase_order_line': {'x_frente_id': 'frente_id', 'x_tipo_requerimiento': 'tipo_requerimiento', 'x_motivo_extraordinario': 'motivo_extraordinario'},
    'product_template': {'x_precio_limite_frente': 'precio_limite_frente'},
}


def migrate(cr, version):
    absorber_modulos(cr, MODULOS, 'gestion_obras', COLUMNAS)
