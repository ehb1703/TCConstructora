# -*- coding: utf-8 -*-
# Herencias de Compras de gestion_obras en un solo archivo (revisión de Gaby): candado presupuestal (T0121) y consolidación (T0135).
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from .consolidacion_requisicion import TIPOS_REQUERIMIENTO

ESTADOS_PRESUPUESTO = {'draft': 'Borrador', 'in_revision': 'En Revisión Técnica', 'op_approved': 'Aprobación Operativa',
                       'approved': 'Base Aprobada (Congelada)'}


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # T0135 - Catálogo de campos: Proyecto Global = Bloque (project.blocks) de la obra de la orden. Opcional: una obra sin bloque
    # se consolida sola (revisión de Gaby, 9-dic-2026).
    proyecto_global_id = fields.Many2one('project.blocks', string='Proyecto Global', related='project_id.block_id', store=True)
    # Regla 5: casilla de validación ejecutiva de Dirección para compras de $100,000 MXN o más
    aprobado_direccion = fields.Boolean(string='Aprobado por Dirección', tracking=True, copy=False)
    requisicion_ids = fields.Many2many('requisition.materials', string='Requisiciones consolidadas', compute='_compute_requisicion_ids')

    def _compute_requisicion_ids(self):
        for order in self:
            order.requisicion_ids = order.order_line.mapped('requisicion_line_ids.req_id')

    # ---- T0121: candado presupuestal contra el Presupuesto Kontrol ----
    budget_warning = fields.Char(string='Aviso presupuestal', compute='_compute_budget_warning',
        help='Aviso previo del Presupuesto Kontrol: la orden no se podra confirmar mientras exista.')

    @api.depends('order_line.price_subtotal', 'order_line.analytic_distribution', 'currency_id', 'state')
    def _compute_budget_warning(self):
        for order in self:
            order.budget_warning = False
            if order.state not in ('draft', 'sent', 'to approve') or not order.id:
                continue
            sin_presupuesto, excedidas = order._budget_check()
            symbol = order.company_id.currency_id.symbol
            partes = [_('la obra de la partida [%(code)s] %(name)s no tiene Presupuesto Control aprobado (%(estado)s)',
                        code=a.code or 'S/C', name=a.name, estado=estado) for a, estado in sin_presupuesto]
            partes += [_('partida [%(code)s] %(name)s: solicitado %(s)s %(req)s, saldo disponible %(s)s %(disp)s, deficit %(s)s %(def)s',
                         code=a.code or 'S/C', name=a.name, s=symbol, req=f"{req:,.2f}", disp=f"{disp:,.2f}", **{'def': f"{req - disp:,.2f}"})
                       for a, req, disp in excedidas]
            if partes:
                order.budget_warning = _('Presupuesto Kontrol: esta orden no se podra confirmar. %s.') % '; '.join(partes)

    def button_confirm(self):
        """
        Sobreescritura del boton de confirmacion de Orden de Compra.
        Valida la suficiencia presupuestal en tiempo real antes de procesar la compra.
        """
        for order in self:
            order._validate_budget_availability()
        return super(PurchaseOrder, self).button_confirm()

    def button_approve(self, force=False):
        """Con la aprobacion en dos pasos la orden se compromete al aprobarla: se vuelve a validar, por si otra orden ya
        consumio el saldo mientras esta esperaba la aprobacion."""
        for order in self:
            order._validate_budget_availability()
        return super().button_approve(force=force)

    def _budget_amounts_by_account(self):
        """Acumula el importe de la orden por partida analitica, en la moneda de la compania. Soporta la distribucion analitica
        nativa (JSON) y las llaves que combinan cuentas de varios planes ("obra,frente"): el importe cuenta completo para cada
        cuenta de la llave."""
        self.ensure_one()
        analytic_amounts = {}
        company_currency = self.company_id.currency_id
        for line in self.order_line:
            # Ignorar lineas de seccion, notas o sin cantidad
            if line.display_type or line.product_qty <= 0 or line.price_subtotal <= 0:
                continue
            # Convertir monto a la moneda de la compania si la compra es en multimoneda (USD/EUR)
            line_amount = line.price_subtotal
            if self.currency_id != company_currency:
                line_amount = self.currency_id._convert(line.price_subtotal, company_currency, self.company_id,
                                                        self.date_order or fields.Date.today())
            for key, percentage in (line.analytic_distribution or {}).items():
                for account_id_str in str(key).split(','):
                    try:
                        account_id = int(account_id_str)
                    except ValueError:
                        continue
                    analytic_amounts[account_id] = analytic_amounts.get(account_id, 0.0) + line_amount * (float(percentage) / 100.0)
        return analytic_amounts

    def _budget_check(self):
        """Compara lo que la orden compromete por partida analitica de obra contra el Presupuesto Kontrol.
        :return: (partidas cuya obra no tiene presupuesto aprobado [(cuenta, estado)], partidas excedidas [(cuenta, solicitado, disponible)])"""
        self.ensure_one()
        company_currency = self.company_id.currency_id
        Account = self.env['account.analytic.account'].sudo()
        sin_presupuesto, excedidas = [], []
        for account_id, requested_amount in self._budget_amounts_by_account().items():
            account = Account.browse(account_id).exists()
            if not account or not account._es_cuenta_de_obra():
                continue
            if not account.presupuesto_control_id:
                otro = self.env['gestion.obra.presupuesto'].sudo().search([('analytic_id', '=', account.id)], limit=1)
                estado = _('existe, en estado "%s"') % ESTADOS_PRESUPUESTO.get(otro.state, otro.state) if otro else _('no existe')
                sin_presupuesto.append((account, estado))
                continue
            available_balance = account.saldo_disponible_compras
            if company_currency.compare_amounts(requested_amount, available_balance) > 0:
                excedidas.append((account, requested_amount, available_balance))
        return sin_presupuesto, excedidas

    def _validate_budget_availability(self):
        """
        Evalua el saldo disponible de cada partida analitica comprometida en las lineas de compra contra el Presupuesto Kontrol y
        detiene la transaccion mediante excepcion de negocio si alguna no tiene presupuesto autorizado o esta sobregirada.
        """
        self.ensure_one()
        symbol = self.company_id.currency_id.symbol
        sin_presupuesto, excedidas = self._budget_check()
        if sin_presupuesto:
            raise UserError(_(
                "BLOQUEO DE SEGURIDAD PRESUPUESTAL - ORDEN DE COMPRA %s\n\n"
                "La obra no tiene un Presupuesto Control autorizado: el modulo de Presupuesto Kontrol es la unica autoridad para "
                "comprometer recursos y, sin un presupuesto en 'Base Aprobada (Congelada)', el saldo disponible es $0.\n\n%s\n\n"
                "Accion Requerida: Solicite que el Presupuesto Control de la obra se capture y se apruebe (Nivel 1, Direccion "
                "General) antes de intentar confirmar este documento."
            ) % (self.name, "\n".join(_("- Partida Analitica: [%s] %s - Presupuesto Control: %s") % (a.code or 'S/C', a.name, estado)
                                      for a, estado in sin_presupuesto)))
        if excedidas:
            exceeded_errors = [
                _("- Partida Analitica: [%s] %s\n"
                  "  * Monto Solicitado en OC: %s %s\n"
                  "  * Saldo Disponible Kontrol: %s %s\n"
                  "  * Sobregiro / Deficit: %s %s") % (
                    a.code or 'S/C', a.name, f"{req:,.2f}", symbol, f"{disp:,.2f}", symbol, f"{req - disp:,.2f}", symbol)
                for a, req, disp in excedidas]
            raise UserError(_(
                "BLOQUEO DE SEGURIDAD PRESUPUESTAL - ORDEN DE COMPRA %s\n\n"
                "El modulo de Presupuesto Kontrol ha rechazado la confirmacion "
                "debido a insuficiencia presupuestal en las siguientes partidas:\n\n%s\n\n"
                "Accion Requerida: Inicie el tramite de una Aditiva Presupuestal o Reubicacion de Saldo "
                "con la Direccion Operativa antes de intentar confirmar este documento."
            ) % (self.name, "\n\n".join(exceeded_errors)))


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    # El frente de cada línea va en la distribución analítica nativa (analytic_distribution "obra,frente"); revisión de Gaby.
    tipo_requerimiento = fields.Selection(TIPOS_REQUERIMIENTO, string='Tipo de Requerimiento')
    motivo_extraordinario = fields.Text(string='Motivo Extraordinario')
    requisicion_line_ids = fields.Many2many('requisition.materials.line', 'requisicion_materiales_compra_rel', 'compra_line_id',
        'requisicion_line_id', string='Líneas de requisición', copy=False)
    # T0137 -> Compras: el Motivo que captura obra en cada línea de la requisición se ve, solo lectura, en la cotización y en la orden.
    # T0141: guardado, para buscar, agrupar y exportar en Compras y conservarlo aunque cambie el origen. Solo en pantalla: NO se imprime
    # en la RFQ ni en la OC que recibe el proveedor (decisión de Max, 9-dic-2026: información interna de la obra).
    motivo = fields.Char(string='Motivo', compute='_compute_motivo', store=True,
        help='Motivo capturado por obra en la requisición de materiales (si la línea consolida varias requisiciones, se listan todos).')

    @api.depends('requisicion_line_ids.motivo', 'order_id.materials_id.line_ids.motivo', 'product_id')
    def _compute_motivo(self):
        for line in self:
            # consolidación (T0135): las líneas de requisición ligadas; proceso anterior: la requisición de la orden, mismo insumo
            origen = line.requisicion_line_ids or line.order_id.materials_id.line_ids.filtered(lambda l: l.product_id == line.product_id)
            line.motivo = ' / '.join(dict.fromkeys(m.strip() for m in origen.mapped('motivo') if m and m.strip())) or False

    def write(self, vals):
        # T0141: el Motivo siempre sale de la requisición (es guardado, pero no se edita ni por consulta directa ni por importación)
        if 'motivo' in vals:
            vals = {k: v for k, v in vals.items() if k != 'motivo'}
        # Matriz, Jefatura de Compras: "Impedida la alteración de cantidades solicitadas por obra sin adenda"
        if 'product_qty' in vals and not self.env.context.get('permitir_cambio_cantidad'):
            for line in self.filtered('requisicion_line_ids'):
                solicitado = sum(line.requisicion_line_ids.mapped('product_qty'))
                if float_compare(vals['product_qty'], solicitado, precision_rounding=line.product_uom.rounding or 0.01):
                    raise UserError(_('No se puede alterar la cantidad solicitada por obra de "%(p)s" (%(q)s) sin adenda.',
                                      p=line.product_id.display_name, q=solicitado))
        res = super().write(vals)
        # Especificación, paso 4: el precio negociado se propaga a cada línea del mismo insumo asociada a su frente
        if 'price_unit' in vals and not self.env.context.get('homologando_precio'):
            for line in self.filtered('requisicion_line_ids'):
                hermanas = line.order_id.order_line.filtered(
                    lambda l: l != line and l.product_id == line.product_id and l.requisicion_line_ids and l.price_unit != line.price_unit)
                hermanas.with_context(homologando_precio=True).write({'price_unit': line.price_unit})
        return res
