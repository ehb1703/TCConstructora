# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
import re

CODIGO_GRUPO = re.compile(r'^[A-Z]{1,2}00$') # GO00, GT00, C00
TIPOS_ADMINISTRATIVOS = ('005', '006')       # existen solo como datos (sin xml_id): se identifican por su código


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
    presupuesto_administrativo = fields.Boolean(string='Presupuesto Administrativo', tracking=True,
        help='Insumo de gasto administrativo (ej. GO01). Se clasifica en un grupo administrativo, su tipo es 005 o 006 y no lleva Clave TC.')
    requiere_contrato = fields.Boolean(string='Requiere contrato', tracking=True,
        help='Regla de los 4 elementos: el contrarecibo de una compra con este insumo (rentas, honorarios, servicios) exige el contrato firmado.')

    CAMPOS_ADMINISTRATIVO = {'presupuesto_administrativo', 'categoria_insumo_id', 'tipo_insumo_id', 'familia_insumo_id', 'clave_insumo', 'default_code'}

    @api.constrains('default_code', 'purchase_ok', 'active')
    def _check_referencia_insumo_unica(self):
        self.product_variant_ids._check_referencia_insumo_unica()

    """Se valida DESPUÉS de crear/guardar y no con @api.constrains: la referencia interna vive en la variante y, al crear la plantilla, la validación 
    corría antes de que la variante existiera (veía el código vacío) """
    @api.model_create_multi
    def create(self, vals_list):
        productos = super().create(vals_list)
        productos.filtered('presupuesto_administrativo')._check_presupuesto_administrativo()
        return productos

    def write(self, vals):
        res = super().write(vals)
        if self.CAMPOS_ADMINISTRATIVO & set(vals):
            self.filtered('presupuesto_administrativo')._check_presupuesto_administrativo()
        return res

    def _check_presupuesto_administrativo(self):
        for p in self.filtered('presupuesto_administrativo'):
            grupo = p.categoria_insumo_id
            if not grupo.presupuesto_administrativo:
                raise ValidationError(_('El insumo administrativo "%s" debe estar en un grupo del Presupuesto Administrativo (ej. GO00).', p.name))
            if p.tipo_insumo_id.codigo not in TIPOS_ADMINISTRATIVOS:
                raise ValidationError(_('El tipo de gasto del insumo administrativo "%s" debe ser 005 INDIRECTOS o 006 ADMINISTRATIVOS.', p.name))
            if p.familia_insumo_id or p.clave_insumo:
                raise ValidationError(_('El insumo administrativo "%s" no lleva familia ni Clave TC.', p.name))
            prefijo = grupo.codigo[:-2]
            codigo = (p.default_code or '').strip().upper()
            if not (codigo.startswith(prefijo) and codigo[len(prefijo):].isdigit() and int(codigo[len(prefijo):]) > 0):
                raise ValidationError(_('El código del insumo administrativo "%(n)s" debe ser %(p)s seguido de su número (ej. %(p)s01).', n=p.name, p=prefijo))

    @api.onchange('presupuesto_administrativo')
    def _onchange_presupuesto_administrativo(self):
        if self.presupuesto_administrativo:
            self.familia_insumo_id = False
            tipo = self.env['product.tipo.insumo'].search([('codigo', '=', '006')], limit=1)
            if tipo and self.tipo_insumo_id.codigo not in TIPOS_ADMINISTRATIVOS:
                self.tipo_insumo_id = tipo


class CategoriaInsumoAdministrativo(models.Model):
    _inherit = 'product.categoria.insumo'

    presupuesto_administrativo = fields.Boolean(string='Grupo del Presupuesto Administrativo', tracking=True,
        help='Grupo de gastos administrativos (ej. GO00 Gastos de oficina). Su clave es de letras terminada en 00 y sus insumos no llevan Clave TC.')

    @api.constrains('codigo', 'presupuesto_administrativo')
    def _check_codigo(self):
        # Sustituye la regla de 3 dígitos de sales_extra solo para los grupos administrativos
        for record in self:
            if record.presupuesto_administrativo:
                if not CODIGO_GRUPO.match(record.codigo or ''):
                    raise ValidationError(_('La clave de un grupo administrativo son 1 o 2 letras mayúsculas terminadas en 00 (ej. GO00, C00).'))
            elif not (record.codigo.isascii() and record.codigo.isdigit() and len(record.codigo) == 3):
                raise ValidationError(_('La clave de la categoría debe ser numérica de 3 dígitos (ej. 020).'))

    @api.onchange('codigo')
    def _onchange_codigo_administrativo(self):
        if self.codigo:
            self.codigo = self.codigo.strip().upper()
