# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import logging

_logger = logging.getLogger(__name__)

class requisitionCatalogMotivos(models.Model):
    _name = 'requisition.catalog.motivos'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Catalogo de motivos'
    
    motivo = fields.Char(string='Motivo')
    description = fields.Char(string='Descripción')
    active = fields.Boolean(string='Activo', default=True)