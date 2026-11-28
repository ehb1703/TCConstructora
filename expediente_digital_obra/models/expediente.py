# -*- coding: utf-8 -*-
from odoo import api, models, _

# Sección 2: las 7 subcarpetas estandarizadas de cada Frente / Bloque / Contrato
SUBCARPETAS = [
    ('01', '01. Legal y Contractual'),
    ('02', '02. Proveedores y Subcontratistas (Cumplimiento)'),
    ('03', '03. Control Técnico y Presupuestal'),
    ('04', '04. Generadores y Levantamientos de Campo'),
    ('05', '05. Estimaciones y Cobro a Cliente'),
    ('06', '06. Pruebas de Calidad y Evidencias'),
    ('07', '07. Comprobantes Fiscales y Facturación'),
]

# Sección 4: perfiles de la matriz -> grupo de Odoo (decisión de TC del 28-nov-2026: grupos reales de TC)
ROLES = {
    'residente': 'requisition_residents.group_requisition_capture',
    'costos': 'requisition_residents.group_costos',
    'estimaciones': 'expediente_digital_obra.group_expediente_estimaciones',
    'finanzas': 'account.group_account_manager',
    'direccion': 'gestion_obras.group_tc_director_general',
}

# Sección 4: matriz de accesos por rol. view = Lectura, edit = Lectura / Escritura; Acceso Total (Dirección) = edit + control de la
# estructura (solo Dirección puede renombrar, mover, archivar o eliminar las carpetas del expediente). Sin Acceso = sin registro.
MATRIZ = {
    '01': {'residente': 'view', 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'edit', 'direccion': 'edit'},
    '02': {'residente': 'view', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'edit', 'direccion': 'edit'},
    '03': {'residente': 'view', 'costos': 'edit', 'estimaciones': 'view', 'finanzas': 'view', 'direccion': 'edit'},
    '04': {'residente': 'edit', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'view', 'direccion': 'edit'},
    '05': {'residente': 'view', 'costos': 'view', 'estimaciones': 'edit', 'finanzas': 'edit', 'direccion': 'edit'},
    '06': {'residente': 'edit', 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'view', 'direccion': 'edit'},
    '07': {'residente': False, 'costos': 'view', 'estimaciones': 'view', 'finanzas': 'edit', 'direccion': 'edit'},
}

NOMBRE_SIN_FRENTE = '[GENERAL] Obra general (sin frente asignado)'


class ExpedienteDigital(models.AbstractModel):
    _name = 'expediente.digital'
    _description = 'Expediente digital de obra (estructura, permisos y archivado)'

    # ------------------------------------------------------------------ estructura
    @api.model
    def raiz(self):
        return self.env.ref('expediente_digital_obra.carpeta_expedientes').sudo()

    def _documentos(self):
        return self.env['documents.document'].sudo().with_context(expediente_estructura=True)

    @api.model
    def carpeta_proyecto(self, project):
        """Proyecto Global: la carpeta de documentos que ya tiene la obra (documents_project), dentro de la carpeta raíz."""
        project = project.sudo()
        if not project.documents_folder_id:
            project._create_missing_folders()
        carpeta = project.documents_folder_id.with_context(expediente_estructura=True)
        raiz = self.raiz()
        if carpeta.folder_id != raiz:
            carpeta.write({'folder_id': raiz.id})
        if carpeta.x_expediente_tipo != 'proyecto':
            carpeta.write({'x_expediente_tipo': 'proyecto', 'x_expediente_project_id': project.id})
        return carpeta

    @api.model
    def carpeta_frente(self, project, frente):
        """Frente / Bloque / Contrato con sus 7 subcarpetas. Sin frente: carpeta [GENERAL] de la obra."""
        carpeta_obra = self.carpeta_proyecto(project)
        D = self._documentos()
        carpeta = D.search([('folder_id', '=', carpeta_obra.id), ('x_expediente_tipo', '=', 'frente'),
                            ('x_expediente_frente_id', '=', frente.id or False)], limit=1)
        if not carpeta:
            nombre = ('[%s] %s' % (frente.code, frente.name) if frente.code else frente.name) if frente else NOMBRE_SIN_FRENTE
            carpeta = D.create({'name': nombre, 'type': 'folder', 'folder_id': carpeta_obra.id, 'owner_id': self.env.ref('base.user_root').id,
                                'x_expediente_tipo': 'frente', 'x_expediente_project_id': project.id, 'x_expediente_frente_id': frente.id or False})
            if frente and frente not in project.sudo().x_expediente_frente_ids:
                project.sudo().with_context(expediente_estructura=True).x_expediente_frente_ids = [(4, frente.id)]
        faltan = [(codigo, nombre) for codigo, nombre in SUBCARPETAS
                  if codigo not in carpeta.children_ids.filtered(lambda c: c.type == 'folder').mapped('x_expediente_subcarpeta')]
        if faltan:
            nuevas = D.create([{'name': nombre, 'type': 'folder', 'folder_id': carpeta.id, 'owner_id': self.env.ref('base.user_root').id,
                                'x_expediente_tipo': 'subcarpeta', 'x_expediente_subcarpeta': codigo, 'x_expediente_project_id': project.id,
                                'x_expediente_frente_id': frente.id or False} for codigo, nombre in faltan])
            self.sincronizar_permisos(nuevas)
        return carpeta

    @api.model
    def subcarpeta(self, project, frente, codigo):
        carpeta = self.carpeta_frente(project, frente)
        return carpeta.children_ids.filtered(lambda c: c.type == 'folder' and c.x_expediente_subcarpeta == codigo)[:1]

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
        """Odoo 18 no asigna permisos por grupo a una carpeta: cada subcarpeta queda cerrada a los usuarios internos y se da
        acceso por persona (Lector / Editor) a los miembros de los grupos de cada rol. Se propaga a lo que contiene la carpeta."""
        carpetas = (carpetas or self._documentos().search([('x_expediente_tipo', '=', 'subcarpeta')])).sudo()
        roles = self.roles_por_persona()
        sistema = self.env.ref('base.user_root').partner_id
        for carpeta in carpetas.filtered(lambda c: c.x_expediente_subcarpeta and c.active):
            deseado = {p.id: self.permiso(carpeta.x_expediente_subcarpeta, r) for p, r in roles.items()}
            actuales = {a.partner_id.id: a.role for a in carpeta.access_ids}
            cambios = {pid: (rol or False, None) for pid, rol in deseado.items() if (rol or False) != (actuales.get(pid) or False)}
            # quien ya no tiene ningún rol pierde el acceso
            cambios.update({pid: (False, None) for pid in actuales if pid not in deseado and pid != sistema.id})
            if cambios or carpeta.access_internal != 'none' or carpeta.access_via_link != 'none':
                carpeta.with_context(expediente_estructura=True).action_update_access_rights(
                    access_internal='none', access_via_link='none', partners=cambios or None)
        return True

    # ------------------------------------------------------------------ archivado automático (sección 5)
    @api.model
    def archivar(self, adjunto, project, frente, codigo, etiquetas=()):
        """Copia el adjunto de un registro del ERP a la subcarpeta del expediente (el original se queda en su registro)."""
        D = self._documentos()
        subcarpeta = self.subcarpeta(project, frente, codigo)
        if not subcarpeta or D.search_count([('x_expediente_origen_id', '=', adjunto.id), ('folder_id', '=', subcarpeta.id)]):
            return D
        copia = adjunto.sudo().with_context(expediente_no_archivar=True).copy({'res_model': adjunto.res_model, 'res_id': adjunto.res_id})
        tags = [self.env.ref(x).id for x in etiquetas]
        return D.create({'name': adjunto.name, 'attachment_id': copia.id, 'folder_id': subcarpeta.id, 'owner_id': self.env.ref('base.user_root').id,
                         'tag_ids': [(6, 0, tags)], 'x_expediente_origen_id': adjunto.id})
