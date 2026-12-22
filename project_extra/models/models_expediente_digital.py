# -*- coding: utf-8 -*-
# T0136 - Arquitectura de Carpetas y Expediente Digital de Obras (en project_extra por indicación de Gaby, 3-dic-2026).
# Las herencias de documents.document, project.blocks y project.project del expediente viven en models_documents_document.py
# y models_project.py (revisión de Gaby: un modelo heredado en un solo archivo por módulo).
# Jerarquía: Expedientes Digitales de Obra > Bloque (project.blocks = "Proyecto Global" del documento) > Contrato (la carpeta de
# documentos que ya tiene cada proyecto = "Frente / Bloque / Contrato") > 7 subcarpetas estandarizadas.
# Trazabilidad: gestion_obras agrega la regla 1 de archivado (requisición extraordinaria de T0135) heredando ir.attachment.
from collections import defaultdict

from markupsafe import Markup
from odoo import api, fields, models, _
from odoo.exceptions import UserError

SUBCARPETAS = [
    ('01', '01. Legal y Contractual'),
    ('02', '02. Proveedores y Subcontratistas (Cumplimiento)'),
    ('03', '03. Control Técnico y Presupuestal'),
    ('04', '04. Generadores y Levantamientos de Campo'),
    ('05', '05. Estimaciones y Cobro a Cliente'),
    ('06', '06. Pruebas de Calidad y Evidencias'),
    ('07', '07. Comprobantes Fiscales y Facturación'),
]
TIPOS = [('raiz', 'Raíz del expediente'), ('bloque', 'Bloque (Proyecto Global)'), ('proyecto', 'Contrato'), ('subcarpeta', 'Subcarpeta')]

# Sección 4: perfil de la matriz -> grupo (decisión de TC del 28-nov-2026). Se resuelven al ejecutarse: si el módulo del grupo no
# está instalado, ese perfil no aplica (project_extra no depende de requisition_residents ni de gestion_obras).
ROLES = {
    'residente': 'requisition_residents.group_requisition_capture',
    'costos': 'requisition_residents.group_costos',
    'estimaciones': 'project_extra.group_expediente_estimaciones',
    'finanzas': 'account.group_account_manager',
    'direccion': 'gestion_obras.group_tc_director_general',
}
GRUPO_DIRECCION = 'gestion_obras.group_tc_director_general'
# view = Lectura, edit = Lectura / Escritura; Acceso Total (Dirección) = edit + control de la estructura. Sin Acceso = sin registro.
MATRIZ = {
    '01': {'residente': 'view', 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'edit', 'direccion': 'edit'},
    '02': {'residente': 'view', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'edit', 'direccion': 'edit'},
    '03': {'residente': 'view', 'costos': 'edit', 'estimaciones': 'view', 'finanzas': 'view', 'direccion': 'edit'},
    '04': {'residente': 'edit', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'view', 'direccion': 'edit'},
    '05': {'residente': 'view', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'edit', 'direccion': 'edit'},
    '06': {'residente': 'edit', 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'view', 'direccion': 'edit'},
    '07': {'residente': False, 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'edit', 'direccion': 'edit'},
}
NOMBRE_SIN_BLOQUE = '[SIN BLOQUE]'
ETAPA_TERMINADA = 'Terminada'
ETIQUETA_APROBADO = 'project_extra.tag_fase_aprobado_por_supervision'
CAMPOS_ESTRUCTURA = {'name', 'folder_id', 'active', 'expediente_tipo', 'expediente_subcarpeta', 'expediente_project_id', 'expediente_block_id'}
CAMPOS_CONGELADOS = {'name', 'datas', 'raw', 'attachment_id', 'url', 'folder_id', 'active', 'tag_ids', 'lock_uid', 'owner_id', 'partner_id',
                     'res_model', 'res_id', 'type'}
PREFIJOS_REPORTE = ('Orden de compra', 'Solicitud de cotización', 'Purchase Order', 'Request for Quotation')


def es_direccion(env):
    return env.su or env.user.has_group('base.group_system') or (env.ref(GRUPO_DIRECCION, raise_if_not_found=False) and env.user.has_group(GRUPO_DIRECCION))


class ExpedienteDigital(models.AbstractModel):
    _name = 'expediente.digital'
    _description = 'Expediente digital de obra (estructura, permisos y archivado)'

    # ------------------------------------------------------------------ estructura
    @api.model
    def raiz(self):
        return self.env.ref('project_extra.carpeta_expedientes').sudo()

    def _documentos(self):
        return self.env['documents.document'].sudo().with_context(expediente_estructura=True)

    @api.model
    def carpeta_bloque(self, bloque):
        """Proyecto Global = Bloque (project.blocks). Los proyectos sin bloque van a la carpeta [SIN BLOQUE]."""
        D, raiz = self._documentos(), self.raiz()
        sistema = self.env.ref('base.user_root').id
        if bloque:
            bloque = bloque.sudo()
            carpeta = bloque.expediente_carpeta_id
            if not carpeta:
                carpeta = D.create({'name': bloque.display_name or _('Bloque %s') % bloque.id, 'type': 'folder', 'folder_id': raiz.id, 'owner_id': sistema,
                                    'expediente_tipo': 'bloque', 'expediente_block_id': bloque.id})
                bloque.with_context(expediente_estructura=True).expediente_carpeta_id = carpeta
            return carpeta.with_context(expediente_estructura=True)
        carpeta = D.search([('folder_id', '=', raiz.id), ('expediente_tipo', '=', 'bloque'), ('expediente_block_id', '=', False)], limit=1)
        return carpeta or D.create({'name': NOMBRE_SIN_BLOQUE, 'type': 'folder', 'folder_id': raiz.id, 'owner_id': sistema, 'expediente_tipo': 'bloque'})

    @api.model
    def carpeta_proyecto(self, project):
        """Contrato = la carpeta de documentos que ya tiene el proyecto (documents_project), dentro de su bloque, con sus 7 subcarpetas."""
        project = project.sudo()
        if not project.documents_folder_id:
            project._create_missing_folders()
        carpeta = project.documents_folder_id.with_context(expediente_estructura=True)
        destino = self.carpeta_bloque(project.block_id if 'block_id' in project._fields else False)
        if carpeta.folder_id != destino:
            carpeta.write({'folder_id': destino.id})
        if carpeta.expediente_tipo != 'proyecto':
            carpeta.write({'expediente_tipo': 'proyecto', 'expediente_project_id': project.id})
        faltan = [(codigo, nombre) for codigo, nombre in SUBCARPETAS
                  if codigo not in carpeta.children_ids.filtered(lambda c: c.type == 'folder').mapped('expediente_subcarpeta')]
        if faltan:
            nuevas = self._documentos().create([{'name': nombre, 'type': 'folder', 'folder_id': carpeta.id, 'owner_id': self.env.ref('base.user_root').id,
                                                 'expediente_tipo': 'subcarpeta', 'expediente_subcarpeta': codigo, 'expediente_project_id': project.id}
                                                for codigo, nombre in faltan])
            self.sincronizar_permisos(nuevas)
        return carpeta

    @api.model
    def subcarpeta(self, project, codigo):
        carpeta = self.carpeta_proyecto(project)
        return carpeta.children_ids.filtered(lambda c: c.type == 'folder' and c.expediente_subcarpeta == codigo)[:1]

    # ------------------------------------------------------------------ permisos (sección 4)
    @api.model
    def roles_por_persona(self):
        roles = {}
        for rol, xmlid in ROLES.items():
            grupo = self.env.ref(xmlid, raise_if_not_found=False)
            for usuario in (grupo.sudo().users if grupo else self.env['res.users']).filtered(lambda u: u.active and not u.share):
                roles.setdefault(usuario.partner_id, set()).add(rol)
        return roles

    @api.model
    def permiso(self, codigo, roles):
        niveles = {MATRIZ[codigo][r] for r in roles}
        return 'edit' if 'edit' in niveles else 'view' if 'view' in niveles else False

    @api.model
    def sincronizar_permisos(self, carpetas=None):
        """Odoo 18 no asigna permisos por grupo a una carpeta: cada subcarpeta queda cerrada a los usuarios internos y se da acceso por
        persona (Lector / Editor) a los miembros de los grupos de cada rol. Se propaga a lo que contiene la carpeta."""
        carpetas = (carpetas or self._documentos().search([('expediente_tipo', '=', 'subcarpeta')])).sudo()
        roles = self.roles_por_persona()
        sistema = self.env.ref('base.user_root').partner_id
        # Las carpetas que requieren el mismo cambio se actualizan juntas: Documentos aplica el cambio a todas (y a su contenido) en una
        # sola instrucción SQL. Una por una, con 609 subcarpetas, guardar un usuario con rol tardaba ~100 s (medido 3-dic-2026).
        deseado_por_codigo = {codigo: {p.id: self.permiso(codigo, r) for p, r in roles.items()} for codigo, __ in SUBCARPETAS}
        lotes = defaultdict(lambda: self.env['documents.document'].sudo())
        for carpeta in carpetas.filtered(lambda c: c.expediente_subcarpeta and c.active):
            deseado = deseado_por_codigo[carpeta.expediente_subcarpeta]
            actuales = {a.partner_id.id: a.role for a in carpeta.access_ids}
            cambios = {pid: (rol or False, None) for pid, rol in deseado.items() if (rol or False) != (actuales.get(pid) or False)}
            cambios.update({pid: (False, None) for pid in actuales if pid not in deseado and pid != sistema.id})
            if cambios or carpeta.access_internal != 'none' or carpeta.access_via_link != 'none':
                lotes[tuple(sorted(cambios.items()))] |= carpeta
        for cambios, lote in lotes.items():
            lote.with_context(expediente_estructura=True).action_update_access_rights(
                access_internal='none', access_via_link='none', partners=dict(cambios) or None)
        return True

    # ------------------------------------------------------------------ archivado automático (sección 5)
    @api.model
    def archivar(self, adjunto, project, codigo, etiquetas=()):
        """Copia el adjunto de un registro del ERP a la subcarpeta del contrato (el original se queda en su registro)."""
        D = self._documentos()
        subcarpeta = self.subcarpeta(project, codigo)
        if not subcarpeta or D.search_count([('expediente_origen_id', '=', adjunto.id), ('folder_id', '=', subcarpeta.id)]):
            return D
        copia = adjunto.sudo().with_context(expediente_no_archivar=True).copy({'res_model': adjunto.res_model, 'res_id': adjunto.res_id})
        tags = [t.id for t in (self.env.ref(x, raise_if_not_found=False) for x in etiquetas) if t]
        return D.create({'name': adjunto.name, 'attachment_id': copia.id, 'folder_id': subcarpeta.id, 'owner_id': self.env.ref('base.user_root').id,
                         'tag_ids': [(6, 0, tags)], 'expediente_origen_id': adjunto.id})

    @api.model
    def desplegar(self):
        """Estructura para todo lo existente (instalación / migración): cada proyecto con cuenta de obra en su bloque, con sus 7 subcarpetas."""
        for proyecto in self.env['project.project'].sudo().search([('account_id', '!=', False)]):
            self.carpeta_proyecto(proyecto)
        self.sincronizar_permisos()


class ResUsersExpediente(models.Model):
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


class ResGroupsExpediente(models.Model):
    _inherit = 'res.groups'

    def write(self, vals):
        res = super().write(vals)
        if 'users' in vals or 'implied_ids' in vals:
            ids_roles = {self.env['ir.model.data']._xmlid_to_res_id(x, raise_if_not_found=False) for x in ROLES.values()}
            if ids_roles & (set(self.ids) | set(self.trans_implied_ids.ids)):
                self.env['expediente.digital'].sudo().sincronizar_permisos()
        return res


class IrAttachmentExpediente(models.Model):
    _inherit = 'ir.attachment'

    @api.model_create_multi
    def create(self, vals_list):
        adjuntos = super().create(vals_list)
        if not self.env.context.get('expediente_no_archivar'):
            adjuntos._expediente_archivar()
        return adjuntos

    def write(self, vals):
        res = super().write(vals)
        # el compositor de correo y el chatter crean el adjunto y luego lo ligan al registro
        if ('res_model' in vals or 'res_id' in vals) and not self.env.context.get('expediente_no_archivar'):
            self._expediente_archivar()
        return res

    def _expediente_archivar(self):
        """Sección 5. Regla 3: facturas XML/PDF adjuntas a órdenes de compra confirmadas de un proyecto -> 07. Comprobantes Fiscales.
        La regla 1 (requisición extraordinaria) la agrega gestion_obras; la 2 (estimaciones) no aplica: no hay módulo de estimaciones."""
        E = self.env['expediente.digital'].sudo()
        for adjunto in self.sudo().filtered(lambda a: a.res_model == 'purchase.order' and a.res_id and not a.res_field):
            orden = self.env['purchase.order'].sudo().browse(adjunto.res_id).exists()
            if orden and orden.project_id.account_id and orden.state in ('purchase', 'done') and self._expediente_es_comprobante(adjunto, orden):
                E.archivar(adjunto, orden.project_id, '07')

    @api.model
    def _expediente_es_comprobante(self, adjunto, orden):
        nombre = (adjunto.name or '').strip()
        es_xml_pdf = (adjunto.mimetype or '') in ('application/pdf', 'application/xml', 'text/xml') or nombre.lower().endswith(('.pdf', '.xml'))
        return es_xml_pdf and not nombre.startswith(PREFIJOS_REPORTE) and orden.name not in nombre
