# -*- coding: utf-8 -*-
"""Recupera lo que la migración 18.0.1.2.0 de T0135 hacía y se perdió al copiarse a la rama de pruebas: las requisiciones con estados del
proceso anterior ('send', 'aprobado') pasan a los de la especificación, y se marcan las ya atendidas por el proceso anterior. No cambia ninguna configuración.
Idempotente. Verificado 21-dic-2026: pruebas y producción tienen
4 'send' y 8 'aprobado'."""
from odoo import SUPERUSER_ID, api
from odoo.addons.gestion_obras.hooks import migrar_estados_requisiciones


def migrate(cr, version):
    if not version:
        return
    migrar_estados_requisiciones(api.Environment(cr, SUPERUSER_ID, {}))
