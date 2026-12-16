# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class ProductProductInsumo(models.Model):
    _inherit = 'product.product'

    @api.constrains('default_code', 'purchase_ok', 'active')
    def _check_referencia_insumo_unica(self):
        # Solo insumos (productos de compra): los conceptos de venta del CRM pueden repetir código entre partidas
        for producto in self.filtered(lambda p: p.purchase_ok and p.active and (p.default_code or '').strip()):
            codigo = producto.default_code.strip()
            # ilike trae candidatos (el _ y el % actúan como comodín); la igualdad exacta sin mayúsculas se decide aquí
            otro = self.search([('id', '!=', producto.id), ('purchase_ok', '=', True), ('default_code', 'ilike', codigo)]).filtered(
                lambda p: (p.default_code or '').strip().lower() == codigo.lower())[:1]
            if otro:
                raise ValidationError(_('Ya existe el insumo %(otro)s con la referencia interna %(codigo)s. No se permiten insumos duplicados.',
                                        otro=otro.display_name, codigo=codigo))


class ProductTemplateInsumo(models.Model):
    _inherit = 'product.template'

    # T0135 Regla 2: precio tope autorizado del insumo (por insumo, no por obra). Se queda en el producto y no en el catálogo de
    # equivalencias: una equivalencia es un código externo por fuente, sin precio, y un insumo tiene 0..N (decisión 9-dic-2026).
    precio_limite_frente = fields.Float(string='Precio tope por frente', digits='Product Price',
        help='Precio unitario máximo autorizado por Costos. Si está en cero se usa el costo del producto.')

    @api.constrains('default_code', 'purchase_ok', 'active')
    def _check_referencia_insumo_unica(self):
        self.product_variant_ids._check_referencia_insumo_unica()
