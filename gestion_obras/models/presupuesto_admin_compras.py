# -*- coding: utf-8 -*-
# T0139 fase 2 (22-dic-2026): el Presupuesto Administrativo en Compras y en el pasivo, según el PDF de la tarea (§4, §5, Vista 3) y la
# planilla (hoja "Gobernanza y Reglas Control"), con las decisiones de Max del 22-dic:
# - Orden de compra ADMINISTRATIVA = sin obra + al menos un insumo administrativo. Las de obra (T0121) y las demás sin obra no cambian.
# - Un departamento por orden (por omisión, el del empleado que la crea).
# - Candado: el saldo del mes (grupo × departamento) = vigente − comprometido − real; al rebasar se bloquea (se libera con aditiva o traspaso).
# - Matriz de aprobación por monto con los niveles T0120: ≤$15k jefe del depto; $15k–50k jefe + N4; $50k–200k N4 + N2; >$200k N4 + N1
#   y cotizaciones alternativas (comité).
# - Regla de los 4 elementos: el pasivo (factura de proveedor) de una compra administrativa solo nace de un contrarecibo autorizado, que
#   exige OC autorizada, XML, recepción y, si el insumo lo requiere, el contrato firmado.
import pytz
from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError
from odoo.tools import float_compare

from .presupuesto_admin import MESES
from .seguridad import NIVEL_1, NIVEL_2, NIVEL_4, NOMBRE_NIVEL

ZONA = 'America/Mexico_City'      # el mes de una orden es el de su aprobación en hora de México (la vista SQL usa la misma zona)
_TOKEN_OC = object()            # solo el propio módulo escribe las aprobaciones de la matriz (no se puede mandar por RPC)
_TOKEN_PASIVO = object()        # solo el contrarecibo autorizado publica la factura de una compra administrativa
APROBACIONES = {'aprobo_admin1_id', 'aprobo_admin2_id', 'fecha_admin1', 'fecha_admin2'}
JEFE = 'jefe'
# rango: (tope incluido, [aprobación 1, aprobación 2], requiere cotizaciones alternativas)
MATRIZ = [(15000.0, [JEFE], False), (50000.0, [JEFE, NIVEL_4], False), (200000.0, [NIVEL_4, NIVEL_2], False), (None, [NIVEL_4, NIVEL_1], True)]


def _nombre_aprobador(clave):
    return _('Jefe del departamento') if clave == JEFE else NOMBRE_NIVEL[clave]


class PurchaseOrderAdministrativa(models.Model):
    _inherit = 'purchase.order'

    department_id = fields.Many2one('hr.department', string='Departamento solicitante', tracking=True, index=True,
        default=lambda self: self.env.user.employee_id.department_id, domain="[('company_id', 'in', [company_id, False])]",
        help='Presupuesto Administrativo: departamento al que se carga la compra (una orden por departamento).')
    es_administrativa = fields.Boolean(string='Compra administrativa', compute='_compute_es_administrativa', store=True, index=True,
        help='Sin obra y con insumos del Presupuesto Administrativo: la controla el Presupuesto Administrativo.')
    aprobo_admin1_id = fields.Many2one('res.users', string='Aprobación 1', readonly=True, copy=False, tracking=True)
    fecha_admin1 = fields.Datetime(string='Fecha aprobación 1', readonly=True, copy=False)
    aprobo_admin2_id = fields.Many2one('res.users', string='Aprobación 2', readonly=True, copy=False, tracking=True)
    fecha_admin2 = fields.Datetime(string='Fecha aprobación 2', readonly=True, copy=False)
    matriz_admin = fields.Char(string='Autorización requerida', compute='_compute_matriz_admin')
    matriz_admin_completa = fields.Boolean(string='Autorización completa', compute='_compute_matriz_admin')

    @api.depends('project_id', 'order_line.product_id.presupuesto_administrativo')
    def _compute_es_administrativa(self):
        for order in self:
            order.es_administrativa = not order.project_id and any(order.order_line.product_id.mapped('presupuesto_administrativo'))

    # --- matriz de aprobación ------------------------------------------------------------------------------------------------------
    def _monto_empresa(self):
        self.ensure_one()
        return self.currency_id._convert(self.amount_total, self.company_id.currency_id, self.company_id,
                                         self.date_order or fields.Date.today())

    def _rango_admin(self):
        monto = self._monto_empresa()
        for tope, aprobadores, comite in MATRIZ:
            if tope is None or float_compare(monto, tope, precision_digits=2) <= 0:
                return aprobadores, comite
        return MATRIZ[-1][1], MATRIZ[-1][2]

    @api.depends('amount_total', 'currency_id', 'es_administrativa', 'aprobo_admin1_id', 'aprobo_admin2_id', 'alternative_po_ids')
    def _compute_matriz_admin(self):
        for order in self:
            if not order.es_administrativa:
                order.matriz_admin = False
                order.matriz_admin_completa = True
                continue
            aprobadores, comite = order._rango_admin()
            hechas = [order.aprobo_admin1_id, order.aprobo_admin2_id][:len(aprobadores)]
            texto = ' → '.join(('✔ ' if hechas[i] else '') + _nombre_aprobador(a) for i, a in enumerate(aprobadores))
            if comite:
                texto += _(' + cotizaciones alternativas (comité de compras)')
            order.matriz_admin = texto
            order.matriz_admin_completa = all(hechas) and (not comite or bool(order.alternative_po_ids))

    def _puede_aprobar(self, clave):
        self.ensure_one()
        if self.env.su:
            return True
        if clave == JEFE:
            return self.department_id.manager_id.user_id == self.env.user
        return self.env.user.has_group(clave)

    def action_aprobar_admin(self):
        """Aprobación de la matriz del Presupuesto Administrativo (planilla, niveles T0120). Dos aprobaciones de usuarios distintos y en orden."""
        for order in self:
            if not order.es_administrativa:
                raise UserError(_('La orden %s no es una compra administrativa.') % order.name)
            if order.state not in ('draft', 'sent'):
                raise UserError(_('La matriz se aprueba antes de confirmar la orden.'))
            if not order.department_id:
                raise UserError(_('Capture el Departamento solicitante.'))
            aprobadores, _comite = order._rango_admin()
            # el jefe del departamento puede no tener permisos de Compras: ya verificado quién aprueba, se registra con permisos del sistema
            sistema = order.sudo().with_context(presupuesto_admin_oc=_TOKEN_OC)
            if not order.aprobo_admin1_id:
                if not order._puede_aprobar(aprobadores[0]):
                    raise UserError(_('La aprobación 1 de esta orden corresponde a: %s.') % _nombre_aprobador(aprobadores[0]))
                sistema.write({'aprobo_admin1_id': self.env.user.id, 'fecha_admin1': fields.Datetime.now()})
            elif len(aprobadores) > 1 and not order.aprobo_admin2_id:
                if order.aprobo_admin1_id == self.env.user and not self.env.su:
                    raise UserError(_('La aprobación 2 la debe dar otra persona.'))
                if not order._puede_aprobar(aprobadores[1]):
                    raise UserError(_('La aprobación 2 de esta orden corresponde a: %s.') % _nombre_aprobador(aprobadores[1]))
                sistema.write({'aprobo_admin2_id': self.env.user.id, 'fecha_admin2': fields.Datetime.now()})
            else:
                raise UserError(_('La orden ya tiene las aprobaciones de su rango.'))
        return True

    def _limpiar_aprobaciones(self):
        con = self.filtered(lambda o: o.aprobo_admin1_id or o.aprobo_admin2_id)
        if con:
            con.with_context(presupuesto_admin_oc=_TOKEN_OC).write({k: False for k in APROBACIONES})
            for o in con:
                o._message_log(body=_('Se borraron las aprobaciones de la matriz porque cambió la orden: vuelva a solicitarlas.'))

    def write(self, vals):
        if APROBACIONES & set(vals) and self.env.context.get('presupuesto_admin_oc') is not _TOKEN_OC:
            raise UserError(_('Las aprobaciones de la matriz solo se dan con el botón "Aprobar (Presupuesto Administrativo)".'))
        res = super().write(vals)
        if {'department_id', 'partner_id', 'currency_id', 'project_id'} & set(vals):
            self.filtered(lambda o: o.state in ('draft', 'sent'))._limpiar_aprobaciones()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('presupuesto_admin_oc') is not _TOKEN_OC:
            vals_list = [{k: v for k, v in vals.items() if k not in APROBACIONES} for vals in vals_list]
        return super().create(vals_list)

    def copy_data(self, default=None):
        return [{k: v for k, v in d.items() if k not in APROBACIONES} for d in super().copy_data(default)]

    def _approval_allowed(self):
        # La compra administrativa se autoriza con su matriz: no vuelve a pasar por la aprobación nativa en dos pasos (un solo umbral por
        # empresa, que es de obra)
        self.ensure_one()
        if self.es_administrativa and self.matriz_admin_completa:
            return True
        return super()._approval_allowed()

    # --- candado de saldo ----------------------------------------------------------------------------------------------------------
    def _check_presupuesto_admin(self, mes=None):
        """Bloquea la orden administrativa si rebasa el saldo del mes de su grupo × departamento (PDF §4.2) o si le falta la matriz."""
        self.ensure_one()
        if not self.es_administrativa:
            return False
        if not self.department_id:
            raise UserError(_('Compra administrativa %s: capture el Departamento solicitante.') % self.name)
        if self.department_id.company_id and self.department_id.company_id != self.company_id:
            raise UserError(_('El departamento %s es de otra empresa.') % self.department_id.name)
        if not self.matriz_admin_completa:
            raise UserError(_('Compra administrativa %(o)s: falta la autorización de la matriz de compras (%(m)s).', o=self.name, m=self.matriz_admin))
        fecha = pytz.utc.localize(self.date_approve or fields.Datetime.now()).astimezone(pytz.timezone(ZONA))   # mismo criterio que la vista
        ejercicio, mes = str(fecha.year), mes or '%02d' % fecha.month
        pres = self.env['gestion.presupuesto.admin'].sudo().search([('company_id', '=', self.company_id.id), ('ejercicio', '=', ejercicio),
                                                                  ('state', '=', 'approved')], limit=1)
        if not pres:
            raise UserError(_('BLOQUEO PRESUPUESTAL - ORDEN %(o)s\n\nLa empresa %(c)s no tiene Presupuesto Administrativo %(e)s aprobado. '
                              'Una compra administrativa requiere presupuesto aprobado (Gestión Presupuestal > Presupuesto Administrativo).',
                              o=self.name, c=self.company_id.name, e=ejercicio))
        if not self.env.context.get('presupuesto_admin_aviso'):
            # dos órdenes a la vez no comparten saldo: el UPDATE bloquea la fila y, con el aislamiento de Odoo (REPEATABLE READ), la segunda
            # transacción falla por serialización y Odoo la reintenta ya viendo la primera (un SELECT … FOR UPDATE solo esperaría)
            self.env.cr.execute('UPDATE gestion_presupuesto_admin SET write_date = write_date WHERE id = %s', (pres.id,))
        solicitado = {}
        for line in self.order_line.filtered(lambda l: not l.display_type and l.product_id.presupuesto_administrativo):
            grupo = line.product_id.categoria_insumo_id
            solicitado[grupo] = solicitado.get(grupo, 0.0) + line.currency_id._convert(line.price_subtotal, self.company_id.currency_id,
                                                                                       self.company_id, self.date_order or fields.Date.today())
        if not self.env.context.get('presupuesto_admin_aviso'):
            self.env.flush_all()   # la consulta de control es una vista SQL: lo pendiente de otras órdenes debe estar escrito en la base
        Control = self.env['gestion.presupuesto.admin.control'].sudo()
        symbol = self.company_id.currency_id.symbol
        errores = []
        for grupo, monto in solicitado.items():
            filas = Control.search([('presupuesto_id', '=', pres.id), ('mes', '=', mes), ('categoria_insumo_id', '=', grupo.id),
                                    ('department_id', '=', self.department_id.id), '|', ('order_id', '=', False), ('order_id', '!=', self.id)])
            autorizado = sum(filas.mapped('autorizado'))
            comprometido, real = sum(filas.mapped('comprometido')), sum(filas.mapped('real'))
            disponible = autorizado - comprometido - real
            if float_compare(monto, disponible, precision_digits=2) > 0:
                errores.append(_('- Grupo %(g)s / %(d)s / %(m)s: autorizado %(s)s %(a)s, comprometido %(s)s %(c)s, real %(s)s %(r)s, '
                                 'disponible %(s)s %(dis)s, solicitado %(s)s %(sol)s, déficit %(s)s %(def)s', g=grupo.display_name,
                                 d=self.department_id.name, m=dict(MESES)[mes], s=symbol, a=f'{autorizado:,.2f}', c=f'{comprometido:,.2f}',
                                 r=f'{real:,.2f}', dis=f'{disponible:,.2f}', sol=f'{monto:,.2f}', **{'def': f'{monto - disponible:,.2f}'}))
        if errores:
            raise UserError(_('BLOQUEO PRESUPUESTAL - ORDEN %(o)s (Presupuesto Administrativo)\n\n%(e)s\n\nAcción requerida: solicite una aditiva '
                              'o un traspaso del mismo departamento (Control Presupuestal la captura; Dirección General la autoriza).',
                              o=self.name, e='\n'.join(errores)))
        return False

    def _aviso_admin(self):
        """Aviso previo en la orden (mismo campo budget_warning que el Presupuesto Kontrol)."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self.with_context(presupuesto_admin_aviso=True)._check_presupuesto_admin()
        except UserError as e:
            return _('Presupuesto Administrativo: esta orden no se podrá confirmar. %s') % str(e.args[0]).replace('\n', ' ')
        return False


class PurchaseOrderLineAdministrativa(models.Model):
    _inherit = 'purchase.order.line'

    def _validate_analytic_distribution(self):
        # El plan OBRA es obligatorio en compras (T0110). Un renglón de insumo administrativo de una orden SIN obra no tiene obra que asignar:
        # su control es el Presupuesto Administrativo por departamento (T0139 fase 2). El resto de los renglones se valida como siempre.
        admin = self.filtered(lambda l: not l.display_type and not l.order_id.project_id and l.product_id.presupuesto_administrativo)
        return super(PurchaseOrderLineAdministrativa, self - admin)._validate_analytic_distribution()

    def _revalidar_admin(self, ordenes):
        # Odoo deja editar una orden confirmada: si es administrativa se vuelve a validar el saldo (fuga cerrada, dictamen fase 2)
        for o in ordenes.filtered(lambda x: x.state in ('purchase', 'done') and x.es_administrativa):
            o._check_presupuesto_admin()

    @api.model_create_multi
    def create(self, vals_list):
        lineas = super().create(vals_list)
        lineas.order_id.filtered(lambda o: o.state in ('draft', 'sent'))._limpiar_aprobaciones()
        self._revalidar_admin(lineas.order_id)
        return lineas

    def write(self, vals):
        res = super().write(vals)
        if {'product_id', 'product_qty', 'price_unit', 'taxes_id', 'discount'} & set(vals):
            self.order_id.filtered(lambda o: o.state in ('draft', 'sent'))._limpiar_aprobaciones()
            self._revalidar_admin(self.order_id)
        return res

    def unlink(self):
        ordenes = self.order_id
        res = super().unlink()
        ordenes.filtered(lambda o: o.state in ('draft', 'sent'))._limpiar_aprobaciones()
        return res


class PresupuestoAdminControl(models.Model):
    """Vista 3 del PDF: autorizado, comprometido (OC sin facturar), real (facturas publicadas) y saldo por grupo × departamento × mes. Es la
    misma fuente que usa el candado (un solo cálculo). Importes en moneda de la empresa y sin IVA."""
    _name = 'gestion.presupuesto.admin.control'
    _description = 'Control del Presupuesto Administrativo (autorizado, comprometido, real, saldo)'
    _auto = False
    _order = 'ejercicio desc, mes, categoria_insumo_id, department_id'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', readonly=True)
    company_id = fields.Many2one('res.company', string='Empresa', readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Moneda')
    ejercicio = fields.Char(string='Ejercicio', readonly=True)
    mes = fields.Selection(MESES, string='Mes', readonly=True)
    categoria_insumo_id = fields.Many2one('product.categoria.insumo', string='Grupo (tipo de gasto)', readonly=True)
    department_id = fields.Many2one('hr.department', string='Departamento', readonly=True)
    product_id = fields.Many2one('product.template', string='Insumo', readonly=True)
    order_id = fields.Many2one('purchase.order', string='Orden de compra', readonly=True)
    autorizado = fields.Monetary(string='Autorizado', readonly=True)
    comprometido = fields.Monetary(string='Comprometido (OC)', readonly=True)
    real = fields.Monetary(string='Real facturado', readonly=True)
    saldo = fields.Monetary(string='Saldo disponible', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT row_number() OVER () AS id, u.* FROM (
                    SELECT p.id AS presupuesto_id, p.company_id, p.ejercicio, l.mes, l.categoria_insumo_id, l.department_id, l.product_id,
                           NULL::int AS order_id, l.importe AS autorizado, 0.0 AS comprometido, 0.0 AS real, l.importe AS saldo
                      FROM gestion_presupuesto_admin_linea l
                      JOIN gestion_presupuesto_admin p ON p.id = l.presupuesto_id AND p.state = 'approved'
                    UNION ALL
                    SELECT p.id, po.company_id, p.ejercicio, to_char(po.date_approve AT TIME ZONE 'UTC' AT TIME ZONE '{ZONA}', 'MM'),
                           pt.categoria_insumo_id, po.department_id, pt.id,
                           po.id, 0.0,
                           GREATEST(pol.price_subtotal / NULLIF(po.currency_rate, 0) - COALESCE(r.real, 0.0), 0.0),
                           COALESCE(r.real, 0.0),
                           - GREATEST(pol.price_subtotal / NULLIF(po.currency_rate, 0), COALESCE(r.real, 0.0))
                      FROM purchase_order_line pol
                      JOIN purchase_order po ON po.id = pol.order_id AND po.state IN ('purchase', 'done') AND po.project_id IS NULL
                           AND po.department_id IS NOT NULL AND po.date_approve IS NOT NULL
                      JOIN product_product pp ON pp.id = pol.product_id
                      JOIN product_template pt ON pt.id = pp.product_tmpl_id AND pt.presupuesto_administrativo
                      JOIN gestion_presupuesto_admin p ON p.company_id = po.company_id AND p.state = 'approved'
                           AND p.ejercicio = to_char(po.date_approve AT TIME ZONE 'UTC' AT TIME ZONE '{ZONA}', 'YYYY')
                      LEFT JOIN (SELECT purchase_line_id, SUM(balance) AS real FROM account_move_line
                                  WHERE parent_state = 'posted' AND purchase_line_id IS NOT NULL GROUP BY purchase_line_id) r
                             ON r.purchase_line_id = pol.id
                     WHERE pol.display_type IS NULL
                ) u
            )""")


class ContrareciboAdministrativo(models.Model):
    _inherit = 'account.contrarecibo'

    es_administrativa = fields.Boolean(related='purchase_id.es_administrativa', string='Compra administrativa')
    requiere_contrato = fields.Boolean(string='Requiere contrato', compute='_compute_requiere_contrato')
    contrato_firmado = fields.Binary(string='Contrato firmado', attachment=True, copy=False)
    contrato_firmado_filename = fields.Char()

    @api.depends('purchase_id.order_line.product_id')
    def _compute_requiere_contrato(self):
        for rec in self:
            rec.requiere_contrato = any(rec.purchase_id.order_line.product_id.mapped('requiere_contrato'))

    def action_validar(self):
        # Regla de los 4 elementos (PDF §5): en una compra administrativa además de OC, recepción y XML, la matriz completa y el contrato
        for rec in self.filtered('es_administrativa'):
            if not rec.purchase_id.matriz_admin_completa:
                raise UserError(_('La orden %s no tiene completa la autorización de la matriz de compras.') % rec.purchase_id.name)
            if rec.requiere_contrato and not rec.contrato_firmado:
                raise UserError(_('Elemento 4: adjunte el Contrato firmado (la compra incluye insumos que lo requieren).'))
        return super().action_validar()

    def _lineas_factura_admin(self):
        """Factura de una compra administrativa ligada a los renglones de la OC (lo recibido y no facturado), con sus impuestos: así el real del
        Presupuesto Administrativo y el 3-way matching ven la factura."""
        self.ensure_one()
        lineas = []
        for pol in self.purchase_id.order_line.filtered(lambda l: not l.display_type and l.qty_to_invoice > 0):
            lineas.append((0, 0, {'product_id': pol.product_id.id, 'name': pol.name, 'quantity': pol.qty_to_invoice,
                                  'product_uom_id': pol.product_uom.id, 'price_unit': pol.price_unit, 'tax_ids': [(6, 0, pol.taxes_id.ids)],
                                  'purchase_line_id': pol.id}))
        return lineas

    def action_autorizar_pago(self):
        administrativos = self.filtered('es_administrativa')
        for rec in administrativos:
            if rec.state != 'programado':
                raise UserError(_('El contra recibo debe estar en estado Programado.'))
            lineas = rec._lineas_factura_admin()
            if not lineas:
                raise UserError(_('La orden %s no tiene cantidades recibidas por facturar.') % rec.purchase_id.name)
            # Compra administrativa: el contrarecibo factura lo recibido y no facturado de la OC (ligado a sus renglones, para el real del
            # presupuesto). Los pagos parciales se hacen por recepciones parciales o pagando la factura en partes; por eso el monto del
            # contrarecibo debe ser el total del XML.
            if float_compare(abs(rec.monto_programado - rec.cfdi_total), 1.0, precision_digits=2) > 0:
                raise UserError(_('Compra administrativa: el monto del contrarecibo (%(m)s) debe ser el total del XML (%(x)s); para pagar en partes, '
                                  'reciba por partes o pague la factura parcialmente.', m=f'{rec.monto_programado:,.2f}', x=f'{rec.cfdi_total:,.2f}'))
            bill = self.env['account.move'].with_context(presupuesto_admin_pasivo=_TOKEN_PASIVO).create({
                'move_type': 'in_invoice', 'partner_id': rec.partner_id.id, 'invoice_date': fields.Date.context_today(rec),
                'ref': f'{rec.name} / {rec.cfdi_uuid}', 'purchase_id': rec.purchase_id.id, 'currency_id': rec.purchase_id.currency_id.id,
                'invoice_line_ids': lineas})
            if float_compare(abs(bill.amount_total - rec.cfdi_total), 1.0, precision_digits=2) > 0:
                raise UserError(_('El total del XML (%(x)s) no coincide con lo recibido por facturar de la orden (%(f)s): revise la factura o la recepción.',
                                  x=f'{rec.cfdi_total:,.2f}', f=f'{bill.amount_total:,.2f}'))
            self.env['ir.attachment'].create([{'name': rec.pdf_filename or f'{rec.name}.pdf', 'datas': rec.pdf_file, 'res_model': 'account.move',
                                               'res_id': bill.id}, {'name': rec.xml_filename or f'{rec.name}.xml', 'datas': rec.xml_file,
                                               'res_model': 'account.move', 'res_id': bill.id}])
            bill.with_context(presupuesto_admin_pasivo=_TOKEN_PASIVO).action_post()
            rec.write({'invoice_id': bill.id, 'state': 'autorizado_pago'})
        return super(ContrareciboAdministrativo, self - administrativos).action_autorizar_pago() if self - administrativos else True


class AccountMoveAdministrativo(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        # El pasivo de una compra administrativa solo nace de un contrarecibo autorizado (regla de los 4 elementos, PDF §5)
        if self.env.context.get('presupuesto_admin_pasivo') is not _TOKEN_PASIVO:
            for move in self.filtered(lambda m: m.move_type == 'in_invoice' and not m.contrarecibo_ids):   # la ya generada se puede re-publicar
                admin = move.invoice_line_ids.filtered(lambda l: l.purchase_line_id.order_id.es_administrativa
                                                       or (not l.purchase_line_id and l.product_id.presupuesto_administrativo))
                if admin:
                    raise UserError(_('La factura %(f)s es de una compra administrativa: el gasto administrativo se compra con Orden de Compra '
                                      'y su factura se registra desde el Contrarecibo (OC autorizada, XML, recepción y, si aplica, contrato '
                                      'firmado). Descarte esta factura y capture el contrarecibo.', f=move.name or move.ref or ''))
        return super()._post(soft=soft)
