# -*- coding: utf-8 -*-
"""Absorber un módulo suelto en otro existente (indicación de Gaby, 3-dic-2026: no un módulo por tarea).
Lo usan las migraciones de project_extra 1.7 (T0136) y gestion_obras 18.0.1.2.0 (T0135, T0121)."""
import logging
from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)


def absorber_modulos(cr, modulos, destino, columnas):
    """Renombra columnas y transfiere a `destino` los registros de `modulos` (compartido con la migración de project_extra)."""
    cr.execute("SELECT name FROM ir_module_module WHERE name IN %s AND state IN ('installed', 'to upgrade', 'to remove')", (tuple(modulos),))
    instalados = tuple(r[0] for r in cr.fetchall())
    if not instalados:
        return False
    _logger.info('%s absorbe los módulos %s', destino, instalados)
    for tabla, cols in columnas.items():
        for viejo, nuevo in cols.items():
            if table_exists(cr, tabla) and column_exists(cr, tabla, viejo) and not column_exists(cr, tabla, nuevo):
                cr.execute('ALTER TABLE "%s" RENAME COLUMN "%s" TO "%s"' % (tabla, viejo, nuevo))
    # vistas: se borran y el módulo destino las vuelve a crear con los campos nuevos
    cr.execute("""DELETE FROM ir_ui_view WHERE id IN (SELECT res_id FROM ir_model_data WHERE module IN %s AND model = 'ir.ui.view')""", (instalados,))
    # definiciones de los campos x_ (ya renombrados): se borran; las de los demás campos las vuelve a registrar el destino
    cr.execute("""DELETE FROM ir_model_fields WHERE name LIKE 'x\\_%%' AND id IN
                  (SELECT res_id FROM ir_model_data WHERE module IN %s AND model = 'ir.model.fields')""", (instalados,))
    cr.execute("DELETE FROM ir_model_data WHERE module IN %s AND model IN ('ir.ui.view', 'ir.model.fields', 'ir.model.fields.selection')", (instalados,))
    # lo demás (grupos, etiquetas, carpetas, cron, acciones automatizadas, menús, permisos, modelos) conserva su id y pasa al destino
    # uno por uno: dos módulos sueltos pueden tener el mismo id (p. ej. model_purchase_order), y el destino ya puede tenerlo
    for modulo in instalados:
        cr.execute("""DELETE FROM ir_model_data d WHERE module = %s AND EXISTS
                      (SELECT 1 FROM ir_model_data o WHERE o.module = %s AND o.name = d.name)""", (modulo, destino))
        cr.execute("UPDATE ir_model_data SET module = %s WHERE module = %s", (destino, modulo))
    for tabla in ('ir_model_relation', 'ir_model_constraint'):
        cr.execute("UPDATE %s SET module = (SELECT id FROM ir_module_module WHERE name = %%s) WHERE module IN "
                   "(SELECT id FROM ir_module_module WHERE name IN %%s)" % tabla, (destino, instalados))
    cr.execute("UPDATE ir_module_module SET state = 'uninstalled', latest_version = NULL WHERE name IN %s", (instalados,))
    return instalados
