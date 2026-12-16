# -*- coding: utf-8 -*-
"""Revisión de Gaby (T0121/T0135, 9-dic-2026): purchase.order.line.frente_id se elimina; el frente vive en la distribución analítica
nativa ("obra,frente"), que es lo que ya usan el candado presupuestal y el comprometido del Presupuesto Kontrol.
- Línea con frente y SIN distribución, o con la distribución por defecto de la obra ({obra: 100}, la que Odoo pone sola): se le escribe
  la del asistente de consolidación (obra,frente o solo frente). No cambia el comprometido: el candado T0121 cuenta las cuentas de obra
  y la obra sigue al 100 %.
- Línea con frente y con OTRA distribución que no lo incluye: no se toca (cambiaría el comprometido de órdenes ya confirmadas);
  se deja en el log para revisarla a mano.
Después se borra la columna (Odoo no borra las columnas de campos eliminados)."""
import json
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'purchase_order_line' AND column_name = 'frente_id'")
    if not cr.fetchone():
        return
    cr.execute("""
        SELECT l.id, l.frente_id, l.analytic_distribution, pp.account_id, fa.root_plan_id, oa.root_plan_id
          FROM purchase_order_line l
          JOIN purchase_order po ON po.id = l.order_id
          LEFT JOIN project_project pp ON pp.id = po.project_id
          LEFT JOIN account_analytic_account fa ON fa.id = l.frente_id
          LEFT JOIN account_analytic_account oa ON oa.id = pp.account_id
         WHERE l.frente_id IS NOT NULL""")
    escritas, revisar = 0, []
    for linea, frente, dist, cuenta_obra, plan_frente, plan_obra in cr.fetchall():
        dist = dist or {}
        if any(str(frente) in str(llave).split(',') for llave in dist):
            continue
        solo_obra = cuenta_obra and list(dist) == [str(cuenta_obra)] and float(dist[str(cuenta_obra)]) == 100.0
        if dist and not solo_obra:
            revisar.append(linea)
            continue
        if not cuenta_obra or cuenta_obra == frente or plan_frente == plan_obra:
            nueva = {str(frente): 100.0}
        else:
            nueva = {f'{cuenta_obra},{frente}': 100.0}
        cr.execute('UPDATE purchase_order_line SET analytic_distribution = %s::jsonb WHERE id = %s', (json.dumps(nueva), linea))
        escritas += 1
    _logger.info('gestion_obras 18.0.1.3.0: %s línea(s) de compra recibieron su frente en la distribución analítica', escritas)
    if revisar:
        _logger.warning('gestion_obras 18.0.1.3.0: %s línea(s) de compra tenían un frente distinto de su distribución analítica y no se '
                        'cambiaron (revisar a mano): ids %s', len(revisar), revisar)
    cr.execute('ALTER TABLE purchase_order_line DROP COLUMN frente_id')
