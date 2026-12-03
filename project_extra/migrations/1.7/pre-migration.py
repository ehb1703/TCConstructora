# -*- coding: utf-8 -*-
"""T0136 pasa a project_extra (indicación de Gaby, 3-dic-2026) y sus campos pierden el prefijo x_. Si la base ya tenía instalado el
módulo suelto expediente_digital_obra se absorbe: columnas renombradas (se conservan), mismos ids de grupo, etiquetas, carpeta raíz y cron."""
from odoo.addons.project_extra.utils_migracion import absorber_modulos

COLUMNAS = {'documents_document': {'x_expediente_tipo': 'expediente_tipo', 'x_expediente_subcarpeta': 'expediente_subcarpeta',
                                   'x_expediente_project_id': 'expediente_project_id', 'x_expediente_origen_id': 'expediente_origen_id'}}


def migrate(cr, version):
    absorber_modulos(cr, ('expediente_digital_obra',), 'project_extra', COLUMNAS)
