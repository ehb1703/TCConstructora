# -*- coding: utf-8 -*-
from . import models


def post_init_hook(env):
    """Despliega el expediente sobre lo que ya existe: la carpeta de cada obra pasa a la raíz 'Expedientes Digitales de Obra',
    se crean las carpetas de los frentes que ya se usan en requisiciones y órdenes de compra, y se aplica la matriz de permisos."""
    E = env['expediente.digital'].sudo()
    obras = env['project.project'].sudo().search([('account_id', '!=', False)])
    for obra in obras:
        E.carpeta_proyecto(obra)
    usados = set()
    for linea in env['requisition.materials.line'].sudo().search([('x_frente_id', '!=', False), ('x_proyecto_id', 'in', obras.ids)]):
        usados.add((linea.x_proyecto_id, linea.x_frente_id))
    for linea in env['purchase.order.line'].sudo().search([('x_frente_id', '!=', False), ('order_id.project_id', 'in', obras.ids)]):
        usados.add((linea.order_id.project_id, linea.x_frente_id))
    for obra, frente in usados:
        E.carpeta_frente(obra, frente)
    E.sincronizar_permisos()


def uninstall_hook(env):
    """Las carpetas de obra regresan a 'Projects' (donde las crea Documentos); los frentes, subcarpetas y documentos se conservan."""
    proyectos = env.ref('documents_project.document_project_folder', raise_if_not_found=False)
    if proyectos:
        carpetas = env['project.project'].sudo().search([('documents_folder_id', '!=', False)]).documents_folder_id
        carpetas.sudo().write({'folder_id': proyectos.id})
