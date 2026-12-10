# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import logging

from .models_expediente_digital import (CAMPOS_CONGELADOS, CAMPOS_ESTRUCTURA, ETIQUETA_APROBADO, SUBCARPETAS, TIPOS,
                                        es_direccion)

_logger = logging.getLogger(__name__)


class DocumentsDocument(models.Model):
    _inherit = 'documents.document'

    # ---- T0136 Expediente digital de obra (antes en models_expediente_digital.py) ----

    expediente_tipo = fields.Selection(TIPOS, string='Nivel del expediente', copy=False, index=True)
    expediente_subcarpeta = fields.Selection(SUBCARPETAS, string='Subcarpeta del expediente', copy=False)
    expediente_project_id = fields.Many2one('project.project', string='Contrato', copy=False, index=True)
    expediente_block_id = fields.Many2one('project.blocks', string='Bloque', copy=False)
    expediente_origen_id = fields.Many2one('ir.attachment', string='Adjunto de origen', copy=False, index=True,
        help='Adjunto del registro del ERP del que se archivó esta copia (requisición, orden de compra).')

    def _expediente_validar_estructura(self):
        if self.filtered('expediente_tipo') and not (self.env.context.get('expediente_estructura') or es_direccion(self.env)):
            raise UserError(_('La estructura del expediente digital de obra (carpeta raíz, bloques, contratos y sus 7 subcarpetas) solo la '
                              'modifica Dirección: no se puede renombrar, mover, archivar ni eliminar.'))

    def _expediente_validar_congelados(self, vals=None):
        """Inalterabilidad (estimaciones aprobadas y obras terminadas). El bloqueo nativo de Odoo exime a los 'Documentos / Administrador'
        (27 de 28 residentes en prod lo son): un documento bloqueado por el sistema solo lo cambia Dirección o el administrador del sistema."""
        if vals is not None and not (CAMPOS_CONGELADOS & set(vals)):
            return
        sistema = self.env.ref('base.user_root')
        congelados = self.filtered(lambda d: d.lock_uid == sistema and d.type != 'folder')
        if congelados and not es_direccion(self.env):
            raise UserError(_('El documento "%s" está congelado (aprobado por supervisión u obra terminada): no se puede modificar, mover, '
                              'archivar, eliminar ni desbloquear. Solo Dirección puede hacerlo.') % congelados[0].name)

    @api.model_create_multi
    def create(self, vals_list):
        documents = super(DocumentsDocument, self).create(vals_list)
        for doc in documents:
            if doc.type == 'folder' or not doc.folder_id:
                continue
            self._auto_vincular_crm_lead(doc)
        documents._expediente_congelar_aprobados()   # T0136
        return documents

    def write(self, vals):
        # T0136: estructura del expediente y documentos congelados
        if CAMPOS_ESTRUCTURA & set(vals):
            self._expediente_validar_estructura()
        self._expediente_validar_congelados(vals)
        res = super(DocumentsDocument, self).write(vals)
        if 'folder_id' in vals or 'attachment_id' in vals:
            for doc in self:
                if doc.type != 'folder':
                    self._auto_vincular_crm_lead(doc)
        if 'tag_ids' in vals:
            self._expediente_congelar_aprobados()   # T0136
        return res

    def unlink(self):
        self._expediente_validar_estructura()
        self._expediente_validar_congelados()
        return super().unlink()

    def _expediente_congelar_aprobados(self):
        """Un documento con la etiqueta 'Aprobado por Supervisión' queda bloqueado por el sistema (ver _expediente_validar_congelados)."""
        aprobado = self.env.ref(ETIQUETA_APROBADO, raise_if_not_found=False)
        if aprobado:
            por_bloquear = self.filtered(lambda d: d.type != 'folder' and aprobado in d.tag_ids and not d.lock_uid)
            if por_bloquear:
                por_bloquear.sudo().write({'lock_uid': self.env.ref('base.user_root').id})

    def _get_folder_hierarchy(self, documento):
        try:
            folder = documento.folder_id
            if not folder:
                return None, None, None

            parent_folder = folder.folder_id
            if not parent_folder:
                return folder, None, None

            grandparent_folder = parent_folder.folder_id
            return folder, parent_folder, grandparent_folder
        except Exception as e:
            _logger.error("Error obteniendo jerarquía de carpetas: %s", str(e))
            return None, None, None


    def _auto_vincular_crm_lead(self, documento):
        try:
            if documento.res_model == 'crm.lead' and documento.res_id:
                return False

            folder, lic_folder, crm_folder = self._get_folder_hierarchy(documento)
            if not folder:
                return False

            folder_name = (folder.name or '').strip()
            if folder_name not in ['Tecnico', 'Economico']:
                return False
            if not lic_folder or not crm_folder:
                return False
            if (crm_folder.name or '').strip() != 'CRM':
                return False

            lic_name = (lic_folder.name or '').strip()
            lead = self.env['crm.lead'].sudo().search(['|', ('no_licitacion', '=', lic_name), ('name', '=', lic_name)], limit=1)
            if not lead:
                return False

            documento.sudo().write({'res_model': 'crm.lead', 'res_id': lead.id})
            lead.message_post(
                body=_('Nuevo documento agregado en %s: %s') % (folder.name, documento.name),
                message_type='notification',
                subtype_xmlid='mail.mt_note')
            return True

        except Exception as e:
            _logger.error('Error vinculando documento con CRM Lead: %s', str(e))
            return False
