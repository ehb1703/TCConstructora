# -*- coding: utf-8 -*-
from odoo import models, fields, api


class AccountAnalyticAccount(models.Model):
    _inherit = 'account.analytic.account'

    # Presupuesto Kontrol es la unica autoridad: el saldo de la partida analitica es el del Presupuesto Control aprobado de la obra
    # (gestion.obra.presupuesto.saldo_disponible_compras). Se calcula al consultarlo (no se guarda): depende de las compras confirmadas.
    presupuesto_control_id = fields.Many2one('gestion.obra.presupuesto', string='Presupuesto Control aprobado',
        help='Presupuesto Control de la obra en estado Base Aprobada (Congelada) ligado a esta cuenta analitica.')
    saldo_disponible_compras = fields.Monetary(string="Saldo Disponibilidad Compras", currency_field='currency_id', compute='_compute_saldo_disponible_compras',
        help="Saldo autorizado en Presupuesto Kontrol disponible para comprometer en compras.")
    """control_type = fields.Selection([('cash', 'Flujo de Efectivo / Kontrol'), ('fiscal', 'Fiscal / SAT')], string='Tipo de Control Predeterminado', 
        default='cash') """
    saldo_disponible_fiscal = fields.Monetary(string='Saldo Disponible Fiscal', compute='_compute_budget_balances', store=False)

    def _compute_saldo_disponible_compras(self):
        for account in self:
            account.saldo_disponible_compras = self.presupuesto_control_id.saldo_disponible_compras if self.presupuesto_control_id else 0.0

    def _es_cuenta_de_obra(self):
        """Partida analitica sujeta al candado: la cuenta de una obra o la de un Presupuesto Control (frentes, partidas y otros
        planes no tienen presupuesto propio y no se controlan aparte)."""
        self.ensure_one()
        return bool(self.env['project.project'].sudo().search_count([('account_id', '=', self.id)])
                    or self.env['gestion.obra.presupuesto'].sudo().search_count([('analytic_id', '=', self.id)]))

    #Revisar el cálculo, va más orientado a lo pagado, ver si se agrega saldo disponible en compras pagado y el otro considerarlo como comprometido
    def _compute_budget_balances(self):
        for account in self:
            budget_lines = self.env['crossovered.budget.lines'].search([('analytic_account_id', '=', account.id), ('crossovered_budget_id.state', '=', 'done')])
            if budget_lines:
                account.saldo_disponible_compras = sum(l.saldo_disponible_compras for l in budget_lines)
                account.saldo_disponible_fiscal = sum(l.saldo_disponible_fiscal for l in budget_lines)
            else:
                account.saldo_disponible_compras = 0.0
                account.saldo_disponible_fiscal = 0.0


