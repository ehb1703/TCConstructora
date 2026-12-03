# -*- coding: utf-8 -*-
from odoo import models, fields, api


class AccountAnalyticAccount(models.Model):
    _inherit = 'account.analytic.account'

    # Presupuesto Kontrol es la unica autoridad: el saldo de la partida analitica es el del Presupuesto Control aprobado de la obra
    # (gestion.obra.presupuesto.saldo_disponible_compras). Se calcula al consultarlo (no se guarda): depende de las compras confirmadas.
    presupuesto_control_id = fields.Many2one('gestion.obra.presupuesto', string='Presupuesto Control aprobado',
        compute='_compute_saldo_disponible_compras',
        help='Presupuesto Control de la obra en estado Base Aprobada (Congelada) ligado a esta cuenta analitica.')
    saldo_disponible_compras = fields.Monetary(
        string="Saldo Disponibilidad Compras",
        currency_field='currency_id',
        compute='_compute_saldo_disponible_compras',
        help="Saldo autorizado en Presupuesto Kontrol disponible para comprometer en compras."
    )

    def _compute_saldo_disponible_compras(self):
        Presupuesto = self.env['gestion.obra.presupuesto'].sudo()
        for account in self:
            presupuesto = Presupuesto.search([('analytic_id', '=', account.id), ('state', '=', 'approved')], limit=1)
            account.presupuesto_control_id = presupuesto
            account.saldo_disponible_compras = presupuesto.saldo_disponible_compras if presupuesto else 0.0

    def _es_cuenta_de_obra(self):
        """Partida analitica sujeta al candado: la cuenta de una obra o la de un Presupuesto Control (frentes, partidas y otros
        planes no tienen presupuesto propio y no se controlan aparte)."""
        self.ensure_one()
        return bool(self.env['project.project'].sudo().search_count([('account_id', '=', self.id)])
                    or self.env['gestion.obra.presupuesto'].sudo().search_count([('analytic_id', '=', self.id)]))
