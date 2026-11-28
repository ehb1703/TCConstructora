# -*- coding: utf-8 -*-
from odoo import api, models

from .expediente import ROLES


def _toca_roles(env, grupos):
    xmlids = set(ROLES.values())
    return any(env['ir.model.data']._xmlid_to_res_id(x, raise_if_not_found=False) in grupos for x in xmlids)


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model_create_multi
    def create(self, vals_list):
        usuarios = super().create(vals_list)
        self.env['expediente.digital'].sudo().sincronizar_permisos()
        return usuarios

    def write(self, vals):
        res = super().write(vals)
        # al cambiar grupos (pantalla de usuario: groups_id / in_group_* / sel_groups_*) o activar/desactivar, se reaplica la matriz
        if 'active' in vals or 'groups_id' in vals or any(k.startswith(('in_group_', 'sel_groups_')) for k in vals):
            self.env['expediente.digital'].sudo().sincronizar_permisos()
        return res


class ResGroups(models.Model):
    _inherit = 'res.groups'

    def write(self, vals):
        res = super().write(vals)
        # alta o baja de usuarios desde la pantalla del grupo, o un grupo que implica a otro
        if ('users' in vals or 'implied_ids' in vals) and _toca_roles(self.env, set(self.ids) | set(self.trans_implied_ids.ids)):
            self.env['expediente.digital'].sudo().sincronizar_permisos()
        return res
