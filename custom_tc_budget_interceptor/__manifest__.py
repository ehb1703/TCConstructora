# -*- coding: utf-8 -*-
{
    'name': 'Grupo Constructor TC - Interceptor Presupuestal',
    'version': '18.0.1.0.0',
    'category': 'Purchases/Budget',
    'summary': 'Bloqueo automatico de Ordenes de Compra por insuficiencia presupuestal en Presupuesto Kontrol (T0121)',
    'description': """
Modulo de Intercepcion Presupuestal para Grupo Constructor TC (Tarea 0121 - Candado e Integracion con el Modulo de Compras)
Garantiza la soberania del modulo de Presupuesto Kontrol.
Valida en tiempo real la disponibilidad en saldo_disponible_compras de la Partida Analitica
al momento de presionar Confirmar Orden en purchase.order.

Adaptacion a Odoo 18 y a Grupo Constructor TC:
- El saldo autorizado vive en el Presupuesto Control de la obra (gestion.obra.presupuesto.saldo_disponible_compras, modulo
  gestion_obras), ligado a la cuenta analitica de la obra; crossovered.budget.lines no existe en Odoo 18.
- Solo autoriza gasto un Presupuesto Control en 'Base Aprobada (Congelada)'. Una obra sin presupuesto aprobado no compra y el
  usuario recibe el motivo.
- Tambien se valida al aprobar la orden (aprobacion en dos pasos), que es cuando se compromete el saldo.
- Distribuciones analiticas que combinan cuentas de varios planes ("obra,frente") se reparten a cada cuenta.
    """,
    'author': 'Grupo Constructor TC',
    'depends': ['purchase', 'account', 'analytic', 'gestion_obras'],
    'data': [
        'views/purchase_order_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
