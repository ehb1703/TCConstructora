# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api, _

from odoo.addons.gestion_obras.hooks import crear_funcion_carga_presupuesto


def update_data(cr):
    crear_funcion_carga_presupuesto(cr)   # única definición en hooks.py


def migrate(cr, version):
    if not version:
        return
    update_data(cr)