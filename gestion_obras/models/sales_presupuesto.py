# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
import logging

_logger = logging.getLogger(__name__)


class saleOrderPresupuesto(models.Model):
    _inherit = 'sale.order'

    def action_presupuesto(self):
        self.env.cr.execute('SELECT carga_presupuesto(' + str(self.id) + ', ' + str(self.opportunity_id.id) + ', ' + str(self.env.user.id) + ')')
        presupuesto = self.env.cr.dictfetchall()