# -*- coding: utf-8 -*-
from markupsafe import Markup
from odoo import api, fields, models, _

ETAPA_TERMINADA = 'Terminada'


class ProjectProject(models.Model):
    _inherit = 'project.project'

    x_expediente_frente_ids = fields.Many2many('account.analytic.account', 'expediente_project_frente_rel', 'project_id', 'frente_id',
        string='Frentes / Contratos del expediente', domain=lambda self: self._dominio_frentes(),
        help='Cada frente agregado aquí tiene su carpeta con las 7 subcarpetas en el expediente digital de la obra. Los frentes que '
             'se usan en requisiciones y órdenes de compra de la obra se agregan solos.')

    @api.model
    def _dominio_frentes(self):
        plan = self.env.ref('gestion_obras.plan_n2_frente', raise_if_not_found=False)
        return [('plan_id', '=', plan.id)] if plan else []

    @api.model_create_multi
    def create(self, vals_list):
        proyectos = super().create(vals_list)
        # las obras nuevas quedan dentro del expediente digital (su carpeta la crea Documentos en 'Projects')
        for proyecto in proyectos.filtered('account_id'):
            self.env['expediente.digital'].carpeta_proyecto(proyecto)
        return proyectos

    def _expediente_terminadas(self):
        # la etapa se lee con permisos de sistema: el campo stage_id solo lo pueden leer quienes 'Usan etapas en el proyecto' y,
        # leído con los permisos del usuario, impedía guardar la obra a todos los demás (hallazgo en pantalla 28-nov)
        if 'stage_id' not in self._fields:
            return self.browse()
        return self.filtered(lambda p: p.sudo().stage_id.with_context(lang='es_MX').name == ETAPA_TERMINADA)

    def write(self, vals):
        terminadas_antes = self._expediente_terminadas() if 'stage_id' in vals else self.browse()
        res = super().write(vals)
        if 'x_expediente_frente_ids' in vals and not self.env.context.get('expediente_estructura'):
            E = self.env['expediente.digital']
            for proyecto in self.filtered('account_id'):
                for frente in proyecto.x_expediente_frente_ids:
                    E.carpeta_frente(proyecto, frente)
        if 'stage_id' in vals:
            (self._expediente_terminadas() - terminadas_antes)._expediente_congelar()
        return res

    def _expediente_congelar(self):
        """Obra Terminada: todos los documentos de su expediente quedan bloqueados (inalterables para auditoría)."""
        sistema = self.env.ref('base.user_root')
        for proyecto in self.filtered('documents_folder_id'):
            documentos = self.env['documents.document'].sudo().search([('id', 'child_of', proyecto.documents_folder_id.id),
                                                                       ('type', '!=', 'folder'), ('lock_uid', '=', False)])
            documentos.write({'lock_uid': sistema.id})
            proyecto.sudo().message_post(body=Markup('<p>%s</p>') % _('Obra Terminada: se congelaron %s documentos de su expediente digital.')
                                         % len(documentos))

    def action_expediente_digital(self):
        """Abre Documentos en la carpeta de la obra (con la URL '/odoo/documents?folder_id=' Odoo abría la última carpeta visitada)."""
        self.ensure_one()
        carpeta = self.env['expediente.digital'].carpeta_proyecto(self)
        action = self.env['ir.actions.act_window']._for_xml_id('documents.document_action')
        action['name'] = _('Expediente digital - %s') % self.name
        action['domain'] = [('folder_id', 'child_of', carpeta.id)]
        action['context'] = {'searchpanel_default_folder_id': carpeta.id, 'default_folder_id': carpeta.id}
        return action
