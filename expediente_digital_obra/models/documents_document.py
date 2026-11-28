# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .expediente import SUBCARPETAS

TIPOS = [('raiz', 'Raíz del expediente'), ('proyecto', 'Proyecto Global'), ('frente', 'Frente / Bloque / Contrato'), ('subcarpeta', 'Subcarpeta')]
CAMPOS_ESTRUCTURA = {'name', 'folder_id', 'active', 'x_expediente_tipo', 'x_expediente_subcarpeta', 'x_expediente_project_id', 'x_expediente_frente_id'}
ETIQUETA_APROBADO = 'expediente_digital_obra.tag_fase_aprobado_por_supervision'
# Lo que no puede cambiar en un documento congelado por el sistema (contenido, nombre, ubicación, etiquetas, archivo y bloqueo)
CAMPOS_CONGELADOS = {'name', 'datas', 'raw', 'attachment_id', 'url', 'folder_id', 'active', 'tag_ids', 'lock_uid', 'owner_id', 'partner_id',
                     'res_model', 'res_id', 'type'}


class DocumentsDocument(models.Model):
    _inherit = 'documents.document'

    x_expediente_tipo = fields.Selection(TIPOS, string='Nivel del expediente', copy=False, index=True)
    x_expediente_subcarpeta = fields.Selection(SUBCARPETAS, string='Subcarpeta del expediente', copy=False)
    x_expediente_project_id = fields.Many2one('project.project', string='Proyecto Global', copy=False, index=True)
    x_expediente_frente_id = fields.Many2one('account.analytic.account', string='Frente / Contrato', copy=False)
    x_expediente_origen_id = fields.Many2one('ir.attachment', string='Adjunto de origen', copy=False, index=True,
        help='Adjunto del registro del ERP del que se archivó esta copia (requisición, orden de compra).')

    def _expediente_puede_estructura(self):
        # Acceso Total de la matriz: solo Dirección (y el sistema) cambia la estructura del expediente
        return self.env.su or self.env.context.get('expediente_estructura') or self.env.user.has_group('base.group_system') \
            or self.env.user.has_group('gestion_obras.group_tc_director_general')

    def _expediente_validar_congelados(self, vals=None):
        """Inalterabilidad (estimaciones aprobadas y obras terminadas). El bloqueo nativo de Odoo exime a los 'Documentos / Administrador'
        (27 de 28 residentes en prod lo son): un documento bloqueado por el sistema solo lo cambia Dirección o el administrador del sistema."""
        if vals is not None and not (CAMPOS_CONGELADOS & set(vals)):
            return
        sistema = self.env.ref('base.user_root')
        congelados = self.filtered(lambda d: d.lock_uid == sistema and d.type != 'folder')
        if congelados and not (self.env.su or self.env.user.has_group('base.group_system')
                               or self.env.user.has_group('gestion_obras.group_tc_director_general')):
            raise UserError(_('El documento "%s" está congelado (aprobado por supervisión u obra terminada): no se puede modificar, mover, '
                              'archivar, eliminar ni desbloquear. Solo Dirección puede hacerlo.') % congelados[0].name)

    def _expediente_validar_estructura(self):
        if self.filtered('x_expediente_tipo') and not self._expediente_puede_estructura():
            raise UserError(_('La estructura del expediente digital de obra (carpeta raíz, obras, frentes y sus 7 subcarpetas) solo la '
                              'modifica Dirección: no se puede renombrar, mover, archivar ni eliminar.'))

    @api.model_create_multi
    def create(self, vals_list):
        documentos = super().create(vals_list)
        documentos._expediente_congelar_aprobados()
        return documentos

    def write(self, vals):
        if CAMPOS_ESTRUCTURA & set(vals):
            self._expediente_validar_estructura()
        self._expediente_validar_congelados(vals)
        res = super().write(vals)
        if 'tag_ids' in vals:
            self._expediente_congelar_aprobados()
        return res

    def unlink(self):
        self._expediente_validar_estructura()
        self._expediente_validar_congelados()
        return super().unlink()

    def _expediente_congelar_aprobados(self):
        """Inalterabilidad: un documento con la etiqueta 'Aprobado por Supervisión' queda bloqueado por el sistema; solo Dirección
        (o el administrador del sistema) puede modificarlo o desbloquearlo (ver _expediente_validar_congelados)."""
        aprobado = self.env.ref(ETIQUETA_APROBADO, raise_if_not_found=False)
        if aprobado:
            por_bloquear = self.filtered(lambda d: d.type != 'folder' and aprobado in d.tag_ids and not d.lock_uid)
            if por_bloquear:
                por_bloquear.sudo().write({'lock_uid': self.env.ref('base.user_root').id})
