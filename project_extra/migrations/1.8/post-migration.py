# -*- coding: utf-8 -*-
"""T0145: cada proyecto queda dentro del Bloque (project.blocks) de su oportunidad.
- Proyectos con oportunidad con bloque y SIN bloque: se les asigna.
- Proyectos con un bloque distinto al de su oportunidad (las migraciones 1.5/1.6 cruzaron mal los ids): se corrigen.
Por ORM, para que el expediente digital (T0136) mueva la carpeta del contrato. Los bloques de proyecto duplicados (1.5 y 1.6 crearon
uno por cada bloque del catálogo, dos veces) no se borran: se usa el de menor id y se reportan en el log."""
import logging
from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    Bloques = env['project.blocks']
    asignados, corregidos = 0, 0
    for proyecto in env['project.project'].search([('lead_id.bloque_id', '!=', False)]):
        bloque = proyecto.lead_id.bloque_id
        if proyecto.block_id.block_id == bloque:
            continue
        if proyecto.block_id:
            corregidos += 1
        else:
            asignados += 1
        proyecto.write({'block_id': Bloques._bloque_de_catalogo(bloque).id})
    cr.execute('SELECT block_id, count(*) FROM project_blocks GROUP BY 1 HAVING count(*) > 1')
    dobles = cr.fetchall()
    _logger.info('project_extra 1.8: %s proyecto(s) recibieron su bloque y %s se corrigieron al bloque de su oportunidad', asignados, corregidos)
    if dobles:
        _logger.warning('project_extra 1.8: %s bloque(s) del catálogo tienen bloques de proyecto duplicados (se usa el de menor id): %s',
                        len(dobles), [b for b, _n in dobles])
