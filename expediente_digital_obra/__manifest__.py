# -*- coding: utf-8 -*-
{
    'name': 'Expediente Digital de Obra',
    'version': '18.0.1.0.0',
    'summary': 'Arquitectura de carpetas, etiquetas, archivado automático y permisos por rol del expediente digital de obra (T0136)',
    'description': """
Tarea 0136 - Arquitectura de Carpetas y Expediente Digital de Obras
===================================================================
Implementa la especificación técnica "Arquitectura de Carpetas y Expediente Digital de Obras en Odoo" de Grupo Constructor TC
sobre el módulo Documentos de Odoo 18:

- Carpeta raíz "Expedientes Digitales de Obra" > Proyecto Global (la carpeta de documentos que ya tiene cada obra) >
  Frente / Bloque / Contrato > 7 subcarpetas estandarizadas (01. Legal y Contractual ... 07. Comprobantes Fiscales y Facturación).
- Etiquetas por categoría (Fase Documental, Tipo de Insumo, Hito / Estimación, Estatus Fiscal / Legal) con la convención
  "Categoría > Etiqueta" (Odoo 18 ya no tiene categorías de etiquetas).
- Matriz de permisos por rol: Odoo 18 no asigna permisos por grupo a una carpeta; el acceso de cada subcarpeta se sincroniza
  por persona (Lector / Editor) con los miembros de los grupos de cada rol.
- Archivado automático: adjuntos de requisiciones extraordinarias a "03. Control Técnico y Presupuestal" (etiqueta
  Extraordinario) y facturas XML/PDF de órdenes de compra confirmadas a "07. Comprobantes Fiscales y Facturación".
- Congelamiento: documentos con la etiqueta "Aprobado por Supervisión" y el expediente completo de una obra Terminada.
- Depuración: la carpeta COMPRAS/<orden>/FACTURAS de project_extra queda solo para órdenes sin obra; el botón Documentos de una
  orden de obra abre su expediente (07. Comprobantes Fiscales y Facturación).
    """,
    'category': 'Productivity/Documents',
    'depends': ['documents', 'documents_project', 'construction_purchase_consolidation', 'gestion_obras', 'requisition_residents',
                'project_extra', 'purchase', 'account'],
    'data': [
        'security/res_groups.xml',
        'data/documents_data.xml',
        'data/ir_cron.xml',
        'views/project_views.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'license': 'LGPL-3',
    'installable': True,
    'application': False,
}
