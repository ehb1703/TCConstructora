# -*- coding: utf-8 -*-
"""T0135 en gestion_obras: lo que hacía la instalación del módulo suelto se aplica una vez al actualizar."""
from odoo import api, SUPERUSER_ID
from odoo.addons.gestion_obras.hooks import aplicar_consolidacion_compras


def migrate(cr, version):
    aplicar_consolidacion_compras(api.Environment(cr, SUPERUSER_ID, {}))
