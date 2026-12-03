# -*- coding: utf-8 -*-
"""T0136: despliega el expediente digital sobre lo existente: Raíz > Bloque > Contrato (carpeta del proyecto) > 7 subcarpetas.
Si venía del módulo suelto (jerarquía anterior Obra > Frente > 7), los documentos de cada frente pasan a la subcarpeta del mismo número del
contrato y las carpetas de frente (ya vacías) se eliminan."""
import logging
from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    E = env['expediente.digital']
    # la jerarquía anterior: el valor 'frente' ya no existe en la selección; se identifican y se limpian por SQL antes de leerlas
    cr.execute("SELECT id FROM documents_document WHERE expediente_tipo = 'frente'")
    ids_frente = [r[0] for r in cr.fetchall()]
    if ids_frente:
        cr.execute("UPDATE documents_document SET expediente_tipo = NULL WHERE id IN %s OR (folder_id IN %s AND type = 'folder')",
                   (tuple(ids_frente), tuple(ids_frente)))
        env.invalidate_all()
    E.desplegar()
    frentes = env['documents.document'].browse(ids_frente).with_context(expediente_estructura=True, active_test=False)
    movidos = 0
    for frente in frentes:
        proyecto = frente.folder_id.expediente_project_id
        for sub in frente.children_ids.filtered(lambda c: c.type == 'folder' and c.expediente_subcarpeta):
            documentos = env['documents.document'].with_context(active_test=False).search([('folder_id', '=', sub.id), ('type', '!=', 'folder')])
            if documentos and proyecto:
                documentos.with_context(expediente_estructura=True).write({'folder_id': E.subcarpeta(proyecto, sub.expediente_subcarpeta).id})
                movidos += len(documentos)
    if frentes:
        restos = env['documents.document'].with_context(active_test=False).search([('id', 'child_of', frentes.ids)])
        if restos.filtered(lambda d: d.type != 'folder'):
            _logger.warning('T0136: quedan documentos en carpetas de frente sin contrato, no se eliminan: %s', restos.filtered(lambda d: d.type != 'folder').ids)
        else:
            restos.with_context(expediente_estructura=True).sudo().unlink()
        _logger.info('T0136: %s documentos de %s carpetas de frente pasaron a las subcarpetas de su contrato', movidos, len(frentes))
