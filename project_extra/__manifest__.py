# -*- coding: utf-8 -*-
{
    'name': 'Extra Proyectos',
    'version': '1.7',
    'summary': 'Extra de proyectos',
    'sequence': 151,
    'description': """
Extra de Proyectos
====================
Personalización del modulo:
    Campos proyecto
    """,
    'category': 'Services/Project',
    'depends': ['base', 'crm', 'sale_crm', 'sale_purchase_project', 'project', 'hr', 'hr_holidays', 'documents', 'documents_project', 'reports', 'product_unspsc', 
        'purchase_requisition', 'contact_extra', 'sales_extra'],
    'data': [
        'data/mail_template_crm.xml',
        'data/mail_template_purchase.xml',
        'data/cron_visita.xml',
        'data/ir_sequence.xml',
        'data/ir_actions_server.xml',
        'data/tipo_campamento_data.xml',
        'data/capacidad_data.xml',
        'security/res_groups.xml',
        'security/ir.model.access.csv',
        'security/expediente_digital_groups.xml',   # T0136
        'views/project_catalogs_views.xml',
        'views/expediente_views.xml',
        'views/project_views.xml',        
        'views/crm_catalog_views.xml',
        'views/crm_views.xml',
        'views/purchase_views.xml',
        'views/refrendo_views.xml',
        'wizard/crm_revert_stage_views.xml',
        'wizard/crm_cotizacion_insumos_views.xml',
        'report/purchase_contract_templates.xml',
        # T0136 Arquitectura de Carpetas y Expediente Digital de Obras
        'data/expediente_digital_data.xml',
        'data/expediente_digital_cron.xml',
        'views/expediente_digital_views.xml',
    ],        
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
    'auto_install': False
}
