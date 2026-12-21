# -*- coding: utf-8 -*-
{
    'name': 'Extra Productos y Precios',
    'version': '1.0',
    'summary': 'Extra de productos y precios',
    'sequence': 151,
    'description': """
Extra de Productos y Precios
====================
Personalización de catálogos
Personalización de ordenes de venta
Factura de Anticipo automática al confirmar orden de venta
    """,
    'category': 'Sales/Sales',
    'depends': ['base', 'product', 'sale_project', 'product_unspsc', 'purchase'],
    'data': [
	# 'data/insumos_catalogo_data.xml' (semilla T0113/T0114: categoría 020 y familia 001) se retiró el 21-dic-2026: la clasificación la lleva
	# catalogo_tc y en pruebas la familia 001 se recreó sin su xml_id, así que cada -u intentaba duplicarla y fallaba (código único).
	# Los registros que ya existen no se borran (eran noupdate).
        'security/ir.model.access.csv',        
        'views/product_views.xml',
        'views/sale_catalog_views.xml',
        'views/project_views.xml',
        'wizard/sale_advance_invoice_wizard_views.xml',
    ],        
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
    'auto_install': False
}
