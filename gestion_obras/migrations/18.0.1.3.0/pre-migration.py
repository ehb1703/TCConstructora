# -*- coding: utf-8 -*-
"""Revisión de Gaby (T0121/T0135, 9-dic-2026): el Proyecto Global pasa de la obra (project.project) al Bloque (project.blocks).
Hasta 18.0.1.2.0 proyecto_global_id era un related guardado de project_id: su valor siempre era la obra, así que no se pierde nada.
Se borran las columnas para que el ORM las cree con la llave hacia project_blocks y las calcule desde project_id.block_id; si se
dejaran, la llave apuntaría a project_project y los ids de obras se leerían como ids de bloques."""
import logging

_logger = logging.getLogger(__name__)
TABLAS = ('purchase_order', 'requisition_materials', 'requisition_materials_line')


def migrate(cr, version):
    for tabla in TABLAS:
        cr.execute(f'ALTER TABLE {tabla} DROP COLUMN IF EXISTS proyecto_global_id')
    _logger.info('gestion_obras 18.0.1.3.0: proyecto_global_id se recalcula como Bloque en %s', ', '.join(TABLAS))
