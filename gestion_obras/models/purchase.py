# -*- coding: utf-8 -*-
# Herencias de Compras de gestion_obras en un solo archivo (revisión de Gaby): candado presupuestal (T0121) y consolidación (T0135).
from odoo import SUPERUSER_ID, _, api, fields, models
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
    # Regla 5: casilla de validación ejecutiva de Dirección para compras desde el umbral de Compras > Ajustes (T0145)
    aprobado_direccion = fields.Boolean(string='Aprobado por Dirección', tracking=True, copy=False)
    requisicion_ids = fields.Many2many('requisition.materials', string='Requisiciones consolidadas', compute='_compute_requisicion_ids')
    # ---- T0142: solicitudes extraordinarias y aditivas ----
    tipo_requerimiento = fields.Selection(TIPOS_REQUERIMIENTO, string='Tipo de Requerimiento', compute='_compute_extraordinario', store=True)
    monto_extraordinario = fields.Monetary(string='Importe extraordinario', compute='_compute_extraordinario', store=True,
        help='Subtotal de las líneas extraordinarias: es lo que debe cubrir la aditiva/extraordinario autorizado (Hard Stop).')
    modificacion_id = fields.Many2one('gestion.obra.modificacion', string='Solicitud extraordinaria / aditiva (REV)', tracking=True,
        copy=False, index=True, domain="[('obra_id', '=', project_id)]")
    # ---- T0121: candado presupuestal contra el Presupuesto Kontrol ----
    budget_warning = fields.Char(string='Aviso presupuestal', compute='_compute_budget_warning',
        help='Aviso previo del Presupuesto Kontrol: la orden no se podra confirmar mientras exista.')

    def _compute_requisicion_ids(self):
        for order in self:
            order.requisicion_ids = order.order_line.mapped('requisicion_line_ids.req_id')

    @api.depends('order_line.tipo_requerimiento', 'order_line.price_subtotal')
    def _compute_extraordinario(self):
        for order in self:
            extra = order.order_line.filtered(lambda l: l.tipo_requerimiento == 'extraordinario' and not l.display_type)
            order.tipo_requerimiento = 'extraordinario' if extra else 'ordinario'
            order.monto_extraordinario = sum(extra.mapped('price_subtotal'))

    def _check_extraordinarios(self):
        """T0142 Hard Stop: una orden con insumos extraordinarios solo se confirma con su solicitud autorizada (APU, aprobación y
        REV del Presupuesto Kontrol) de la misma obra y por un importe que alcance. Devuelve el motivo del bloqueo o False."""
        self.ensure_one()
        if self.tipo_requerimiento != 'extraordinario':
            return False
        mod = self.modificacion_id.sudo()   # lectura del estado y monto autorizado (Compras solo consulta la solicitud)
        if not mod:
            return _('Tiene insumos extraordinarios y no está ligada a una solicitud extraordinaria/aditiva. Precios Unitarios la '
                     'registra con "Solicitar APU / aditiva"')
        estados = dict(mod._fields['state'].selection)
        if mod.state != 'approved':
            return _('su solicitud %(m)s está en "%(e)s": falta el APU, la autorización y la actualización del Presupuesto Kontrol',
                     m=mod.name, e=estados.get(mod.state))
        if mod.obra_id != self.project_id:
            return _('la solicitud %(m)s es de otra obra (%(o)s)', m=mod.name, o=mod.obra_id.display_name)
        # la solicitud debe cubrir los insumos extraordinarios de ESTA orden (no sirve una aditiva ajena de la misma obra)
        extra = self.order_line.filtered(lambda l: l.tipo_requerimiento == 'extraordinario' and not l.display_type)
        no_cubiertos = extra.product_id - mod.linea_ids.product_id
        if no_cubiertos:
            return _('la solicitud %(m)s no cubre los insumos %(p)s', m=mod.name, p=', '.join(no_cubiertos.mapped('display_name')))
        empresa = self.company_id.currency_id
        convertir = lambda o: o.currency_id._convert(o.monto_extraordinario, empresa, o.company_id, o.date_order or fields.Date.today())
        usado = sum(convertir(o) for o in mod.compra_ids.filtered(lambda o: o != self and o.state in ('to approve', 'purchase', 'done')))
        propio = convertir(self)
        autorizado = (mod.currency_id or empresa)._convert(mod.monto_total_afectacion, empresa, self.company_id, fields.Date.today())
        if empresa.compare_amounts(propio + usado, autorizado) > 0:
            return _('el importe extraordinario %(s)s %(p)s más lo ya comprado con %(m)s (%(s)s %(u)s) supera lo autorizado (%(s)s %(a)s)',
                     s=empresa.symbol, p=f"{propio:,.2f}", m=mod.name, u=f"{usado:,.2f}", a=f"{autorizado:,.2f}")
        return False

    def action_solicitar_extraordinario(self):
        """T0142 pasos 1-3: Precios Unitarios (o Control Presupuestal) registra, desde la cotización, la aditiva o el extraordinario con
        las líneas extraordinarias; ahí captura el APU. Aditiva si todos los insumos ya están en el presupuesto; si no, extraordinario."""
        self.ensure_one()
        if not (self.env.user.has_group('gestion_obras.group_precios_unitarios') or self.env.user.has_group('gestion_obras.group_tc_budget_control')):
            raise UserError(_('Solo Precios Unitarios o Control Presupuestal registran la solicitud extraordinaria/aditiva.'))
        if self.modificacion_id:
            raise UserError(_('La orden ya está ligada a la solicitud %s.') % self.modificacion_id.name)
        
        extra = self.order_line.filtered(lambda l: l.tipo_requerimiento == 'extraordinario' and not l.display_type)
        if not extra:
            raise UserError(_('La orden no tiene insumos extraordinarios.'))
        
        presupuesto = self.env['gestion.obra.presupuesto'].search([('obra_id', '=', self.project_id.id), ('state', '=', 'approved')], limit=1)
        if not presupuesto:
            raise UserError(_('La obra %s no tiene Presupuesto Control aprobado: no se puede registrar la aditiva.') % self.project_id.display_name)
        # tipo_solicitud llega como 'Ordinaria' (default) u 'Ordinario'/'Extraordinario' (asistente, .title()): la comparación con
        # 'ordinaria' en minúsculas nunca coincidía y toda solicitud salía como extraordinario
        if (self.tipo_solicitud or '').strip().lower().startswith('ordinari'):
            tipo_movimiento = 'aditiva'
        else:
            tipo_movimiento = 'extraordinario'
        
        partidas = {p.product_id.id: p for p in presupuesto.partida_ids if p.product_id and not p.es_extraordinario}
        aditiva = all(l.product_id.id in partidas for l in extra)
        motivos = [m for m in dict.fromkeys((l.motivo_extraordinario or l.motivo or '').strip() for l in extra) if m]
        mod = self.env['gestion.obra.modificacion'].create({'presupuesto_id': presupuesto.id, 'tipo_movimiento': tipo_movimiento, 
            'justificacion': '\n'.join(motivos) or _('Insumos extraordinarios de %s') % self.name,
            'linea_ids': [(0, 0, {'product_id': l.product_id.id, 'descripcion': l.name, 'cantidad': l.product_qty, 'precio_unitario': l.price_unit,
                                'tipo_movimiento': tipo_movimiento, 'tipo_id': l.product_id.tipo_insumo_id.id, 
                                'partida_id': partidas[l.product_id.id].id if aditiva else False}) for l in extra]})
        self.with_context(gestion_obras_sistema=True).modificacion_id = mod
        mod._message_log(body=_('Registrada desde la compra %(c)s por %(u)s.', c=self.name, u=self.env.user.name))
        return {'type': 'ir.actions.act_window', 'res_model': 'gestion.obra.modificacion', 'res_id': mod.id, 'view_mode': 'form'}


    def _exigir_liga_por_boton(self, vals_list):
        # T0142: la solicitud se liga solo con "Solicitar APU / aditiva" (no a mano ni por consulta directa: saltaría el Hard Stop)
        if any(v.get('modificacion_id') for v in vals_list) and not self.env.su and not self.env.context.get('gestion_obras_sistema'):
            raise UserError(_('La solicitud extraordinaria/aditiva se liga con el botón "Solicitar APU / aditiva" (Precios Unitarios).'))

    @api.model_create_multi
    def create(self, vals_list):
        self._exigir_liga_por_boton(vals_list)
        return super().create(vals_list)

    def write(self, vals):
        if 'modificacion_id' in vals:
            self._exigir_liga_por_boton([dict(vals, modificacion_id=vals['modificacion_id'] or True)])
        return super().write(vals)

    def _avisar_extraordinario(self):
        """T0142 paso 2: al generarse una cotización con insumos extraordinarios avisa (bitácora + correo) a Precios Unitarios y a
        Compras y les deja una actividad con responsable y fecha."""
        grupo = self.env.ref('gestion_obras.group_precios_unitarios', raise_if_not_found=False)
        pu = grupo.sudo().users.filtered('active') if grupo else self.env['res.users']
        for order in self.filtered(lambda o: o.tipo_requerimiento == 'extraordinario'):
            destinatarios = pu | order.user_id
            order.message_post(body=_('Solicitud EXTRAORDINARIA (importe %(s)s %(m)s): Precios Unitarios debe hacer el APU y registrar la '
                                      'aditiva; Compras recaba cotizaciones. La orden queda bloqueada hasta su autorización.',
                                      s=order.currency_id.symbol, m=f"{order.monto_extraordinario:,.2f}"),
                               partner_ids=destinatarios.partner_id.ids, subtype_xmlid='mail.mt_comment',
                               author_id=self.env.ref('base.partner_root').id)   # aviso automático: no depende del correo de quien consolida
            # Actividades a nombre del sistema (como el aviso): asignarlas notifica al responsable con el usuario actual como autor y, si
            # este no tiene correo, fallaba toda la generación de la cotización (hallazgo 21-dic-2026)
            sistema = order.with_user(SUPERUSER_ID)
            for u in pu:
                sistema.activity_schedule('mail.mail_activity_data_todo', user_id=u.id, summary=_('APU: solicitud extraordinaria %s') % order.name)
            if order.user_id:
                sistema.activity_schedule('mail.mail_activity_data_todo', user_id=order.user_id.id,
                                        summary=_('Seguimiento: cotizar insumos extraordinarios %s') % order.name)
    

    def _budget_amounts_by_account(self):
        # Obtiene el importe total de la compra asociado a la obra.
        self.ensure_one()
        company_currency = self.company_id.currency_id
        total = 0.0
        for line in self.order_line:
            if line.display_type or line.product_qty <= 0 or line.price_subtotal <= 0:
                continue

            amount = line.price_subtotal
            if self.currency_id != company_currency:
                amount = self.currency_id._convert(amount, company_currency, self.company_id, self.date_order or fields.Date.today())
            total += amount
        return total


    def _oportunidad_compra(self):
        """Oportunidad (licitación) de la compra: la de la orden (project_extra.lead_id) o la de su obra. purchase.order no tiene
        'opportunity_id': abrir una cotización en borrador de una obra sin Kontrol tronaba (hallazgo 18-dic-2026)."""
        self.ensure_one()
        return self.lead_id or self.project_id.lead_id

    def _preoperative_budget_check(self):
        # Valida los importes de compra contra el presupuesto preoperativo, agrupando por tipo de insumo.
        self.ensure_one()
        Preoperativo = self.env['gestion.obra.presupuesto.preoperativo'].sudo()
        oportunidad = self._oportunidad_compra()
        if not oportunidad:   # sin licitación, buscar lead_id = False podría tomar el preoperativo de otra obra
            return [(self.project_id, _('La obra no tiene oportunidad CRM (licitación) para su Presupuesto Preoperativo'))], []
        preoperativo = Preoperativo.search([('lead_id', '=', oportunidad.id)], limit=1)
        if not preoperativo:
            return [(self.project_id, _('No existe Presupuesto Preoperativo'))], []

        currency = preoperativo.currency_id
        excedidas = []
        importes = {}
        # Agrupar importes solicitados por tipo de insumo
        for line in self.order_line.filtered(lambda l: not l.display_type and l.product_qty > 0):
            tipo = line.tipo_insumo_id or line.product_id
            importe = line.price_subtotal
            if self.currency_id != currency:
                importe = self.currency_id._convert(importe, currency, preoperativo.company_id, self.date_order or fields.Date.today())

            importes[tipo.id] = importes.get(tipo.id, 0.0) + importe

        # Validar cada tipo de insumo
        for tipo_id, solicitado in importes.items():
            tipo = self.env['product.tipo.insumo'].browse(tipo_id)
            # Presupuesto autorizado para el tipo de insumo
            autorizado = preoperativo.tipo_ids.filtered(lambda t: t.tipo_insumo_id.id == tipo_id)[:1]
            if not autorizado:
                excedidas.append((tipo, solicitado, 0.0))
                continue

            # Compromisos anteriores, excluyendo las líneas de la OC actual
            comprometido = sum(preoperativo.line_ids.filtered(lambda l: l.tipo_insumo_id.id == tipo_id and l.purchase_line_id.order_id != self
                ).mapped('amount_committed'))
            disponible = autorizado.amount_budgeted - comprometido
            # Validar disponibilidad
            if currency.compare_amounts(solicitado, disponible) > 0:
                excedidas.append((tipo, solicitado, disponible))

        return [], excedidas


    def _budget_check(self):
        # Valida el importe de cada tipo de insumo contra el presupuesto autorizado de la obra.
        self.ensure_one()
        Presupuesto = self.env['gestion.obra.presupuesto'].sudo()
        PurchaseLine = self.env['purchase.order.line'].sudo()
        sin_presupuesto = []
        excedidas = []
        presupuesto = Presupuesto.search([('obra_id', '=', self.project_id.id), ('state', '=', 'approved')], limit=1)
        if not presupuesto:
            # Si no existe Kontrol, validar contra el Preoperativo
            sin_preoperativo, excedidas = self._preoperative_budget_check()
            if sin_preoperativo:
                return sin_preoperativo, []

            if excedidas:
                return [], excedidas

            # El preoperativo tiene presupuesto suficiente. Se conserva el flujo de revisión preoperativa.
            return [(self.project_id, _('Validado contra Presupuesto Preoperativo'))], []

        # Agrupar importe solicitado por tipo de insumo
        importes = {}
        for line in self.order_line:
            if line.display_type or line.product_qty <= 0:
                continue

            tipo = line.tipo_insumo_id
            if not tipo:
                sin_presupuesto.append((line.product_id.display_name, _('no tiene tipo de insumo configurado')))
                continue

            importe = line.price_subtotal
            if self.currency_id != self.company_id.currency_id:
                importe = self.currency_id._convert(importe, self.company_id.currency_id, self.company_id, self.date_order or fields.Date.today()                )

            importes[tipo.id] = importes.get(tipo.id, 0.0) + importe

        for tipo_id, solicitado in importes.items():
            tipo = self.env['product.tipo.insumo'].browse(tipo_id)
            # Presupuesto autorizado para el tipo de insumo
            control = presupuesto.tipo_ids.filtered(lambda r: r.tipo_insumo_id.id == tipo_id)[:1]
            if not control:
                sin_presupuesto.append((tipo.display_name, _('no tiene presupuesto autorizado')))
                continue

            # Compras confirmadas de la misma obra y tipo
            lineas_comprometidas = PurchaseLine.search([('order_id.project_id', '=', self.project_id.id), ('order_id.state', 'in', ('purchase', 'done')),
                ('tipo_insumo_id', '=', tipo_id), ('display_type', '=', False),])
            comprometido = 0.0
            for linea in lineas_comprometidas:
                importe = linea.price_subtotal
                if linea.currency_id != presupuesto.currency_id:
                    importe = linea.currency_id._convert(importe, presupuesto.currency_id, presupuesto.company_id, 
                        linea.order_id.date_order or fields.Date.today())

                comprometido += importe
            
            # Saldo disponible del tipo de insumo
            disponible = control.monto_control
            if presupuesto.currency_id.compare_amounts(solicitado, disponible) > 0:
                excedidas.append((tipo, solicitado, disponible))
        return sin_presupuesto, excedidas


    @api.depends('order_line.price_subtotal', 'currency_id', 'state', 'project_id', 'modificacion_id.state', 'order_line.tipo_requerimiento',
                 'department_id', 'es_administrativa', 'aprobo_admin1_id', 'aprobo_admin2_id')
    def _compute_budget_warning(self):
        for order in self:
            order.budget_warning = False
            if order.state not in ('draft', 'sent', 'to approve') or not order.id:
                continue
            if not order.project_id:
                order.budget_warning = order._aviso_admin() if order.es_administrativa else False   # T0139 fase 2
                continue

            sin_presupuesto, excedidas = order._budget_check()
            symbol = order.company_id.currency_id.symbol
            # sin_presupuesto mezcla registros (la obra) y textos (insumo o tipo): se muestran tal cual (hallazgo 21-dic-2026: el aviso
            # tronaba con "'str' object has no attribute 'display_name'" y no se podía abrir la orden)
            partes = [_('%(obra)s: %(estado)s', obra=getattr(obra, 'display_name', obra), estado=estado) for obra, estado in sin_presupuesto]
            partes += [_('Tipo de insumo %(tipo)s: solicitado %(s)s %(req)s, disponible %(s)s %(disp)s, déficit %(s)s %(def)s', tipo=tipo.display_name,
                s=symbol, req=f'{req:,.2f}', disp=f'{disp:,.2f}', **{'def': f'{req - disp:,.2f}'}) for tipo, req, disp in excedidas]
            extra = order._check_extraordinarios()
            if extra:
                partes.append(extra)

            if partes:
                order.budget_warning = _('Presupuesto Kontrol: esta orden no se podrá confirmar. %s.') % '; '.join(partes)


    def button_confirm(self):
        #Sobreescritura del boton de confirmacion de Orden de Compra. Valida la suficiencia presupuestal en tiempo real antes de procesar la compra.
        for order in self:
            resultado = order._validate_budget_availability()
            if resultado:
                return {'type': 'ir.actions.client', 'tag': 'display_notification',
                    'params': {
                        'title': _('Presupuesto Preoperativo'),
                        'message': _('Las líneas de la orden %s fueron enviadas al presupuesto preoperativo para su revisión.') % order.name,
                        'type': 'warning',
                        'sticky': False,}}
        return super(PurchaseOrder, self).button_confirm()

    def button_approve(self, force=False):
        """Con la aprobacion en dos pasos la orden se compromete al aprobarla: se vuelve a validar, por si otra orden ya consumio el saldo mientras esta 
            esperaba la aprobacion. """
        for order in self:
            resultado = order._validate_budget_availability()
            if resultado:
                return resultado
        return super().button_approve(force=force)


    def _guardar_lineas_preoperativo(self):
        #Guarda las líneas de la OC en el presupuesto preoperativo.
        self.ensure_one()
        if not self._oportunidad_compra():
            raise UserError(_('La obra no tiene una oportunidad CRM relacionada. No es posible identificar el presupuesto preoperativo.'))

        Preoperativo = self.env['gestion.obra.presupuesto.preoperativo'].sudo()
        preoperativo = Preoperativo.search([('lead_id', '=', self._oportunidad_compra().id)], limit=1)
        if not preoperativo:
            raise UserError(_('No existe un Presupuesto Preoperativo para la oportunidad %s.') % self._oportunidad_compra().display_name)

        LineaPreoperativa = self.env['gestion.obra.presupuesto.preoperativo.line'].sudo()
        for linea in self.order_line.filtered(lambda l: not l.display_type and l.product_id):
            # Evitar duplicar registros de la misma línea de compra
            existente = LineaPreoperativa.search([('purchase_line_id', '=', linea.id)], limit=1)
            if existente:
                continue

            importe = linea.price_subtotal
            if linea.currency_id != preoperativo.currency_id:
                importe = linea.currency_id._convert(importe, preoperativo.currency_id, preoperativo.company_id, self.date_order or fields.Date.today())

            LineaPreoperativa.create({'preoperativo_id': preoperativo.id, 'product_id': linea.product_id.id, 
                'name': linea.name or linea.product_id.display_name, 'purchase_line_id': linea.id, 'amount_committed': importe})

        preoperativo.message_post(body=_('Se recibieron líneas de la orden de compra %s ' 'para su revisión presupuestal.') % self.name)
        return True


    def _validate_budget_availability(self):
        """Evalua el saldo disponible de cada partida analitica comprometida en las lineas de compra contra el Presupuesto Kontrol y
        detiene la transaccion mediante excepcion de negocio si alguna no tiene presupuesto autorizado o esta sobregirada. """
        self.ensure_one()
        symbol = self.company_id.currency_id.symbol
        motivo = self._check_extraordinarios()   # T0142 Hard Stop
        if motivo:
            raise UserError(_("BLOQUEO DE SEGURIDAD PRESUPUESTAL - ORDEN DE COMPRA %(o)s\n\nLa orden %(m)s.\n\nAccion Requerida: la solicitud "
                              "extraordinaria/aditiva debe tener su APU, la autorizacion de Direccion y la actualizacion del Presupuesto "
                              "Kontrol (REV) antes de confirmar.", o=self.name, m=motivo))
        if not self.project_id:
            # T0121 (regla vigente desde el 3-dic): una orden sin obra no la controla el presupuesto de obra. Si es una compra ADMINISTRATIVA
            # (insumos del Presupuesto Administrativo) la controla su presupuesto (T0139 fase 2); las demás sin obra pasan como antes.
            return self._check_presupuesto_admin()
        sin_presupuesto, excedidas = self._budget_check()
        if sin_presupuesto:
            self._guardar_lineas_preoperativo()
            return True

        if excedidas:
            # Kontrol por tipo de insumo: sus campos son codigo/nombre (con code/name el bloqueo tronaba en lugar de explicarse)
            exceeded_errors = [
                _("- Tipo de insumo: [%s] %s\n"
                  "  * Monto Solicitado en OC: %s %s\n"
                  "  * Saldo Disponible Kontrol: %s %s\n"
                  "  * Sobregiro / Deficit: %s %s") % (
                    a.codigo or 'S/C', a.nombre, f"{req:,.2f}", symbol, f"{disp:,.2f}", symbol, f"{req - disp:,.2f}", symbol)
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
    tipo_insumo_id = fields.Many2one('product.tipo.insumo', string='Tipo de Insumo', related='product_id.product_tmpl_id.tipo_insumo_id', store=True,
        index=True)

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
