# -*- coding: utf-8 -*-
{
    'name': 'Gestión Presupuestal',
    'version': '18.0.1.6.0',
    'summary': 'Contratos y subcontratos de obra con candado de expediente digital',
    'sequence': 165,
    'description': """
Gestión Presupuestal
====================
Motor de reglas de negocio para contratistas y proveedores de obra.
Submódulos de esta versión:
- Expediente digital y gobernanza contractual (sobre el expediente de contactos de project_extra).
- Contratos y subcontratos.
- Presupuesto Kontrol: base congelada, aditivas, deductivas, extraordinarios y órdenes de cambio.
- Contabilidad analítica Kontrol: planes N1 a N5, N1 obligatorio, frente y partida en las tareas.
- Matriz jerárquica de autorizaciones: niveles 1 a 4, candados de aprobación y ordenación exclusiva de pagos.
- Control documental de contrarrecibos vinculados a OC, recepción y CFDI sin afectar pasivo hasta autorización.
    """,
    'category': 'Gestión Presupuestal',
    'depends': ['base', 'mail', 'account', 'analytic', 'purchase', 'hr_timesheet', 'sale_timesheet', 'stock_analytic', 'account_batch_payment', 
        'project_extra', 'catalogo_tc', 'requisition_residents', 'base_automation'],
    'data': [
        'security/res_groups.xml',
        'security/ir.model.access.csv',
        'security/ir_rule.xml',
        'views/res_config_views.xml',
        'data/ir_sequence.xml',
        'data/tipos_contratista_data.xml',
        #.'data/kontrol_analitica_data.xml',
        'data/mail_template_gestion.xml',
        'views/gestion_obra_contrato_views.xml',
        'views/gestion_obra_presupuesto_views.xml',
        'views/presupuesto_admin_views.xml',   # T0139 (después del menú Presupuestos)
        'views/crm_presupuesto_views.xml',
        'views/sales_presupuesto_views.xml',
        'views/gestion_obra_modificacion_views.xml',
        'views/project_task_views.xml',
        'views/pagos_views.xml',
        'report/gestion_report.xml',
        'report/report_contract_template.xml',
        'wizard/preoperative_transfer_wizard_views.xml',
        'wizard/contrato_motivo_wizard_views.xml',   # T0152
        # T0135 Consolidación de Compras y Requisiciones
        'views/consolidacion_requisicion_views.xml',
        'views/consolidacion_compras_views.xml',
        'wizard/consolidacion_crear_rfq_views.xml',
        'data/consolidacion_base_automation.xml',
        'views/model_contrarecibo_views.xml',
        'views/administrativo_views.xml',   # T0139
        'views/presupuesto_admin_compras_views.xml',   # T0139 fase 2 (hereda la vista de contrarecibos)
    ],
    # 'demo': ['data/kontrol_analitica_demo.xml',],
    'pre_init_hook': 'pre_init_hook',
    'post_init_hook': 'post_init_hook',
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
    'auto_install': False
}
