# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html_escape
from markupsafe import Markup
from datetime import date, datetime, timedelta, time
from dateutil.relativedelta import relativedelta
import json
import logging

_logger = logging.getLogger(__name__)


class requisitionResidents(models.Model):
    _name = 'requisition.residents'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'name'
    _description = 'Requisiciones de Residentes de Obras'

    def _get_project_domain_list(self):
        if self.env.user.has_group('requisition_residents.group_requisition_admin'):
            projects = self.env['project.project'].search([('stage_id.name','!=','Cancelada')])
            return projects.ids
        employee = self.env['hr.employee'].search([('user_id','=',self.env.user.id)])
        obras = self.env['hr.employee.obra'].search([('employee_id','=',employee.id), ('fecha_fin','=',False), ('project_id.active','=',True), ('project_id.stage_id.name','!=','Cancelada')])
        return obras.mapped('project_id').ids

    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        res['project_domain'] = json.dumps([('id', 'in', self._get_project_domain_list())])
        return res

    name = fields.Char(string='Nombre')
    active = fields.Boolean(string='Activo', default=True)
    finicio = fields.Date(string='Periodo Inicial')
    ffinal = fields.Date(string='Periodo Final')
    project_id = fields.Many2one('project.project', string='Obra')
    project_domain = fields.Char(readonly=True, store=False, default='[]')
    employee_id = fields.Many2one('hr.employee', string='Responsable')
    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    amount_untaxed = fields.Float(string='Importe sin IVA', compute='_compute_amount', store=True, readonly=True, tracking=True)
    amount_total = fields.Float(string='Importe con IVA', compute='_compute_amount', store=True, readonly=True)
    out_time = fields.Boolean(string='Fuera de tiempo', default=False)
    state = fields.Selection(selection=[('draft','Borrador'), ('send','Enviado'), ('aprobado','Aprobado'), ('req','Requisición')],
        string='Estatus', default='draft', tracking=True)
    line_ids = fields.One2many('requisition.residents.line', 'req_id', string='Resumen')
    destajo_ids = fields.One2many('requisition.destajo', 'req_id', string='Destajo')
    acarreo_ids = fields.One2many('requisition.acarreos', 'req_id', string='Acarreos')
    campamento_ids = fields.One2many('requisition.campamentos', 'req_id', string='Campamentos')
    maquinaria_ids = fields.One2many('requisition.maquinaria', 'req_id', string='Maquinaria')
    cash_ids = fields.One2many('requisition.cash', 'req_id', string='Caja Chica')
    fuel_ids = fields.One2many('requisition.fuel', 'req_id', string='Combustible')
    nom_ids = fields.One2many('requisition.nomina', 'req_id', string='Nomina')
    other_ids = fields.One2many('requisition.other', 'req_id', string='Otros gastos')
    rweekly_id = fields.Many2one('requisition.weekly', readonly=True)

    @api.depends('line_ids.amount_untaxed', 'line_ids.amount_total')
    def _compute_amount(self):
        for req in self:
            total_untaxed, total = 0.0, 0.0
            for line in req.line_ids:
                total_untaxed += line.amount_untaxed
                total += line.amount_total
            req.amount_untaxed = total_untaxed
            req.amount_total = total

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None):
        """if self.env.user.login == 'admin':
            return super()._search(domain, offset=offset, limit=limit, order=order)"""

        # Solo el residente se limita a sus obras/capturas. Quien procesa las requisiciones (Costos, Encargado, Compras) las ve todas aunque
        # también tenga Captura (hallazgo e2e 8-dic-2026: el comprador real veía 0 de 20 y no podía consolidar). Misma regla que materiales.
        user = self.env.user
        procesa = any(user.has_group(g) for g in (
            'requisition_residents.group_requisition_admin', 'requisition_residents.group_materials_view_all',
            'requisition_residents.group_costos', 'requisition_residents.group_encargado', 'purchase.group_purchase_user'))
        if user.has_group('requisition_residents.group_requisition_capture') and not procesa:
            if self.env.context.get('_bypass_req_search'):
                return super()._search(domain, offset=offset, limit=limit, order=order)
            employee = self.env['hr.employee'].search([('user_id', '=', self.env.user.id)], limit=1)
            if employee:
                project_ids = self.with_context(_bypass_req_search=True).sudo().search([
                    ('employee_id', '=', employee.id)
                ]).mapped('project_id').ids
                if project_ids:
                    domain = list(domain) + ['|', ('project_id', 'in', project_ids), ('create_uid', '=', self.env.user.id)]
                else:
                    domain = list(domain) + [('create_uid', '=', self.env.user.id)]
            else:
                domain = list(domain) + [('create_uid', '=', self.env.user.id)]

        return super()._search(domain, offset=offset, limit=limit, order=order)


    @api.onchange('finicio')
    def validar_fechas(self):
        if self.finicio:
            semana = self.env['requisition.residents'].search([('finicio','=',self.finicio), ('state','=','req')])
            if len(semana) >= 1:
                self.finicio = None
                raise ValidationError('La Requisición semanal ya fue generada para la fecha seleccionada.')
            if self.finicio.weekday() != 0:
                self.finicio = None
                raise ValidationError('La requisición debe iniciar en lunes')
            # T0103: rango permitido = 2 semanas atras hasta 1 semana adelante (en lunes)
            hoy = fields.Date.context_today(self)
            lunes_actual = hoy - timedelta(days=hoy.weekday())
            limite_inferior = lunes_actual - timedelta(days=14)
            limite_superior = lunes_actual + timedelta(days=7)
            if self.finicio < limite_inferior or self.finicio > limite_superior:
                self.finicio = None
                raise ValidationError('La fecha de inicio debe ser un lunes entre el %s y el %s (desde 2 semanas atras hasta 1 semana adelante).' % (limite_inferior.strftime('%d/%m/%Y'), limite_superior.strftime('%d/%m/%Y')))

            self.ffinal = self.finicio + timedelta(days=6)

        if self.finicio and self.ffinal:
            dias = self.ffinal - self.finicio
            if dias.days > 6:
                raise ValidationError('El periodo seleccionado es mayor a una semana.')

    @api.onchange('project_id')
    def _onchange_project_company(self):
        if not self.project_id:
            return
        proj = self.project_id
        # 1. Directo via lead_id
        if proj.lead_id and proj.lead_id.empresa_concursante_id:
            self.company_id = proj.lead_id.empresa_concursante_id
            return
        # 2. Buscar lead por no_licitacion o nombre del proyecto
        lead = self.env['crm.lead'].search([
            ('empresa_concursante_id', '!=', False),
            '|', ('no_licitacion', '=', proj.licitacion if proj.licitacion else False),
                 ('name', 'ilike', proj.name)
        ], limit=1)
        if lead and lead.empresa_concursante_id:
            self.company_id = lead.empresa_concursante_id

    @api.onchange('finicio','project_id')
    def validar_obra(self):
        if self.finicio and self.project_id:
            existe = self.env['requisition.residents'].search([('finicio','=',self.finicio), ('project_id','=',self.project_id.id), ('id','!=',self.id)])
            if existe:
                self.project_id = None
                raise ValidationError('Ya existe una requisición para la obra en el periodo seleccionado')

    def action_resumen(self):
        req_lines = []
        if self.nom_ids:
            total = 0
            fe = 0
            total_fiscal = 0
            ff = 0
            relacion = ''
            for rec in self.nom_ids:
                if rec.salary != 0:
                    if rec.employee_id.bank_account_id.type_pay == 'fiscal':
                        total_fiscal += rec.salary
                        ff += 1
                    else:
                        total += rec.salary
                        fe += 1
                    relacion = relacion + str(rec.id) + ','
            if relacion != '':
                lines = {'category': 'Nómina', 'relacion': relacion[:-1], 'description': 'Nómina', 'partner_id': self.employee_id.work_contact_id.id, 
                    'fuerza_untaxed': fe, 'amount_untaxed': total, 'fuerza_total': ff, 'amount_total': total_fiscal}
                req_lines.append((0, 0, lines))
        
        if self.fuel_ids:
            self.env.cr.execute('''SELECT partner_id, SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN amount ELSE 0 END) fiscal, 
                    SUM(CASE WHEN ra.type_pay IN ('EFECTIVO', '') OR ra.type_pay IS NULL THEN amount ELSE 0 END) efectivo
                FROM requisition_fuel ra WHERE req_id = ''' + str(self.id) + ' GROUP BY 1')
            combustible = self.env.cr.dictfetchall()
            for rec in combustible:
                lines = {'category': 'Combustible', 'description': 'Combustible', 'partner_id': rec['partner_id'], 'amount_untaxed': rec['efectivo'], 
                    'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))
        
        if self.cash_ids:
            total = 0
            total_fiscal = 0
            relacion = ''
            if self.state == 'draft':
                for rec in self.cash_ids:
                    if rec.amount >= 2000:
                        raise ValidationError('El importe capturado en Caja Chica rebasa los limites. Favor de solicitar mediante una orden de compra.')
                    if rec.amount != 0:
                        if rec.type_comp == 'fact':
                            total_fiscal += rec.amount
                        else:
                            total += rec.amount
                        relacion = relacion + str(rec.id) + ','
                if relacion != '':
                    lines = {'category': 'Caja Chica', 'relacion': relacion[:-1], 'description': 'Reposición de Caja Chica', 
                        'partner_id': self.employee_id.work_contact_id.id, 'amount_untaxed': total, 'amount_total': total_fiscal}
                    req_lines.append((0, 0, lines))
            else:
                for rec in self.cash_ids:
                    if rec.amount >= 2000:
                        raise ValidationError('El importe capturado en Caja Chica rebasa los limites. Favor de solicitar mediante una orden de compra.')
                    if rec.amount != 0 and rec.comp:
                        if rec.type_comp == 'fact':
                            total_fiscal += rec.amount
                        else:
                            total += rec.amount
                        relacion = relacion + str(rec.id) + ','
                if relacion != '':
                    lines = {'category': 'Caja Chica', 'relacion': relacion[:-1], 'description': 'Reposición de Caja Chica', 
                        'partner_id': self.employee_id.work_contact_id.id, 'amount_untaxed': total, 'amount_total': total_fiscal}
                    req_lines.append((0, 0, lines))
        
        if self.campamento_ids:
            self.env.cr.execute('''SELECT partner_id, SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN price ELSE 0 END) fiscal, 
                    SUM(CASE WHEN ra.type_pay IN ('EFECTIVO', '') OR ra.type_pay IS NULL THEN price ELSE 0 END) efectivo
                FROM requisition_campamentos ra WHERE req_id = ''' + str(self.id) + ' GROUP BY 1')
            campamento = self.env.cr.dictfetchall()
            for rec in campamento:
                lines = {'category': 'Renta', 'description': 'Renta', 'partner_id': rec['partner_id'], 'amount_untaxed': rec['efectivo'], 
                    'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))
        
        if self.maquinaria_ids:
            self.env.cr.execute('''SELECT partner_id, tipo_maquinaria, SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN ra.total ELSE 0 END) fiscal,
                    SUM(CASE WHEN ra.type_pay IN ('EFECTIVO', '') OR ra.type_pay IS NULL THEN ra.total ELSE 0 END) efectivo
                FROM requisition_maquinaria ra WHERE req_id = ''' + str(self.id) + ' GROUP BY 1, 2')
            maquinaria = self.env.cr.dictfetchall()
            for rec in maquinaria:
                if rec['tipo_maquinaria'] == 'ligera':
                    desc = 'Maquinaria Ligera'
                elif rec['tipo_maquinaria'] == 'pesada':
                    desc = 'Maquinaria Pesada'
                else:
                    desc = 'Maquinaria'
                lines = {'category': 'Renta', 'description': desc, 'partner_id': rec['partner_id'], 'amount_untaxed': rec['efectivo'],
                    'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))
        
        if self.acarreo_ids:
            self.env.cr.execute('''SELECT partner_id, SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN amount ELSE 0 END) fiscal, 
                    SUM(CASE WHEN ra.type_pay IN ('EFECTIVO', '') OR ra.type_pay IS NULL THEN amount ELSE 0 END) efectivo 
                FROM requisition_acarreos ra WHERE req_id = ''' + str(self.id) + ' GROUP BY 1')
            acarreo = self.env.cr.dictfetchall()
            for rec in acarreo:
                lines = {'category': 'Acarreos', 'description': 'Acarreos', 'partner_id': rec['partner_id'], 'amount_untaxed': rec['efectivo'], 
                    'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))
        
        if self.destajo_ids:
            self.env.cr.execute('''SELECT pp.nombre, partner_id, SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN amount_total ELSE 0 END) fiscal, 
                    SUM(CASE WHEN ra.type_pay = 'EFECTIVO' THEN amount_total ELSE 0 END) efectivo, 
                    SUM(CASE WHEN ra.type_pay = 'FISCAL' THEN fuerza ELSE 0 END) ffiscal, 
                    SUM(CASE WHEN ra.type_pay = 'EFECTIVO' THEN fuerza ELSE 0 END) fefectivo
                FROM requisition_destajo ra LEFT JOIN project_piecework pp ON ra.DESTAJO_ID = pp.ID WHERE ra.amount_total != 0 AND req_id = ''' + 
                str(self.id) + ' GROUP BY 1, 2')
            destajo = self.env.cr.dictfetchall()
            for rec in destajo:
                lines = {'category': 'Destajo', 'description': rec['nombre'], 'partner_id': rec['partner_id'], 'fuerza_untaxed': rec['fefectivo'], 
                    'amount_untaxed': rec['efectivo'], 'fuerza_total': rec['ffiscal'], 'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))

        if self.other_ids:
            self.env.cr.execute('''SELECT partner_id, SUM(CASE WHEN ro.type_pay = 'FISCAL' THEN amount ELSE 0 END) fiscal, 
                    SUM(CASE WHEN ro.type_pay = 'EFECTIVO' THEN amount ELSE 0 END) efectivo
                FROM requisition_other ro WHERE ro.amount != 0 AND req_id = ''' + str(self.id) + ' GROUP BY 1')
            other = self.env.cr.dictfetchall()
            for rec in other:
                lines = {'category': 'Otros Gastos', 'description': 'Otros Gastos', 'partner_id': rec['partner_id'], 'amount_untaxed': rec['efectivo'], 
                    'amount_total': rec['fiscal']}
                req_lines.append((0, 0, lines))

        if self.line_ids:
            self.line_ids.unlink()

        self.write({'line_ids': req_lines})


    def _get_emails(self, grupo=None):
        emails = set()
        group = self.env.ref(grupo, raise_if_not_found=False)
        if group:
            for user in group.users.filtered(lambda u: u.active and u.partner_id and u.partner_id.email):
                emails.add(user.partner_id.email.strip())

        for rec in self.project_id.type_id.technicalcat_id.email_ids:
            if rec.work_email:
                emails.add(rec.work_email.strip())
            elif rec.private_email:
                emails.add(rec.private_email.strip())
            elif rec.address_id.email:
                emails.add(rec.address_id.email.strip())
            else:
                raise UserError(('No existen correos configurados del empleado %s') % rec.name)

        return sorted(e for e in emails if '@' in e)


    def _post_html(self, title, old_stage=None, new_stage=None):
        parts = [f'<p>{html_escape(title)}</p>']
        if old_stage or new_stage:
            parts.append(
                f'<p>{html_escape(_('De'))} <b>{html_escape((old_stage and old_stage.name) or '-')}</b> '
                f'{html_escape(_('a'))} <b>{html_escape((new_stage and new_stage.name) or '-')}</b>.</p>')
        body = '<div>' + ''.join(parts) + '</div>'
        self.message_post(body=Markup(body), message_type='comment', subtype_xmlid='mail.mt_note')

    def action_send(self):
        existe = self.env['requisition.residents'].search([('finicio','=',self.finicio), ('project_id','=',self.project_id.id), ('id','!=',self.id)])
        if existe:
            self.project_id = None
            raise ValidationError('Ya existe una requisición para la obra en el periodo seleccionado')
        if (self.amount_untaxed + self.amount_total) in (0, 0.0):
            raise ValidationError('No existe información en la requisición.')
        
        semana = self.env['requisition.residents'].search([('finicio','=',self.finicio), ('state','=','req')])
        if len(semana) >= 1:
            self.finicio = None
            raise ValidationError('La Requisición semanal ya fue generada para la fecha seleccionada.')
        if self.finicio.weekday() != 0:
            self.finicio = None
            raise ValidationError('La requisición debe iniciar en lunes')

        self.action_resumen()
        # Generar archivo y adjuntarlo
        correos_list = self._get_emails('requisition_residents.group_requisition_admin')
        template = self.env.ref('requisition_residents.mail_tmpl_requisition_residents', raise_if_not_found=False)

        try:
            correos = ', '.join(correos_list)
            email_values = {'model': 'requisition_residents', 'email_to': correos}
            template.send_mail(self.id, force_send=True, email_values=email_values)
            self._post_html(_('Se envió correo a: ') + correos)
        except Exception:
            self._post_html(_('Error al enviar el correo'))

        fecha = datetime.combine(self.ffinal, time())
        normal = fecha + timedelta(days=1, hours=15)
        hoy = datetime.now()
        if hoy > normal:
            self.out_time = True

        self.state = 'send'

     
    def action_nomina(self):
        self.env.cr.execute('SELECT COUNT(*) FROM requisition_residents rr JOIN hr_employee_obra heo ON rr.project_id = heo.project_id WHERE rr.id = ' + 
            str(self.id) + ''' AND (rr.finicio BETWEEN heo.fecha_inicio AND rr.ffinal OR heo.fecha_inicio IS NULL)
            AND NOT EXISTS (SELECT * FROM hr_payslip hp WHERE hp.employee_id = heo.employee_id AND rr.finicio = hp.date_from)''')
        count = self.env.cr.dictfetchall()
        if count[0]['count'] != 0:
            raise ValidationError('Existen empleados a los que les falta generar nómina')

        self.env.cr.execute('''SELECT hp.employee_id, he.job_id, hpp.importe 
            FROM requisition_residents rr JOIN hr_payslip_project hpp ON rr.project_id = hpp.project_id 
                                        JOIN hr_payslip hp ON hpp.payslip_id = hp.id AND rr.finicio = hp.date_from
                                        JOIN hr_employee he ON hp.employee_id = he.id
            WHERE rr.id = ''' + str(self.id))
        rows = self.env.cr.dictfetchall()
        for x in rows:
            self.env['requisition.nomina'].create({'req_id':self.id, 'employee_id':x['employee_id'], 'job_id':x['job_id'], 'salary':x['importe']})


    def action_confirm(self):
        # Se comenta para realizar pruebas
        """c = 0
        ccamp = len(self.campamento_ids.filtered(lambda u: not u.account_id))
        cmaq = len(self.maquinaria_ids.filtered(lambda u: not u.account_id))
        ccar = len(self.acarreo_ids.filtered(lambda u: not u.account_id))
        cdest = len(self.destajo_ids.filtered(lambda u: not u.account_id))
        cfuel = len(self.fuel_ids.filtered(lambda u: not u.account_id))
        c = ccamp + cmaq + ccar + cdest
        if c != 0:
            raise ValidationError('Hay información sin la cuenta bancaria a depositar, favor de revisar.')"""

        self.action_resumen()
        self.state = 'aprobado'

    def action_reset_draft(self):
        """T0103: Regresar requisicion de estado 'req' a 'draft' (solo con permiso)."""
        if not self.env.user.has_group('requisition_residents.group_requisition_reset_draft'):
            raise UserError('No tiene permiso para regresar la requisición a borrador.')
        if self.state not in ('send', 'aprobado', 'req'):
            raise UserError('Solo se puede regresar a borrador desde Enviado, Aprobado o Requisición.')
        # Desvincular de la requisicion semanal
        weekly = self.rweekly_id
        self.write({'state': 'draft', 'rweekly_id': False})
        # Limpiar lineas de resumen
        self.line_ids.unlink()
        if weekly and not weekly.reqres_ids:
            # Si la semanal queda sin requisiciones vinculadas, avisar
            weekly.message_post(body='La requisición %s fue regresada a borrador.' % self.name)



    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals['name'] = self.env['ir.sequence'].next_by_code('requisition.resident.name')
            employee = self.env['hr.employee'].search([('user_id','=',self.env.user.id)])
            if employee:
                vals['employee_id'] = employee.id
        records = super().create(vals_list)
        records._auto_resumen()
        return records

    def write(self, vals):
        res = super().write(vals)
        # T0103: auto-actualizar Resumen cuando cambian las pestanas de gastos
        campos_gastos = {'destajo_ids','acarreo_ids','campamento_ids','maquinaria_ids','cash_ids','fuel_ids','nom_ids','other_ids'}
        if campos_gastos & set(vals.keys()) and not self.env.context.get('_skip_auto_resumen'):
            self._auto_resumen()
        return res

    def _auto_resumen(self):
        # T0103: recalcula line_ids (Resumen) automaticamente, solo en draft, sin romper el guardado.
        # flush_all garantiza que el SQL crudo de action_resumen lea las lineas hijas ya persistidas.
        self.env.flush_all()
        for rec in self:
            if rec.state == 'draft':
                try:
                    rec.with_context(_skip_auto_resumen=True).action_resumen()
                except Exception:
                    pass


class requisitionResidentsLine(models.Model):
    _name = 'requisition.residents.line'
    _description = 'Resumen de la requisición'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    req_id = fields.Many2one('requisition.residents', readonly=True)
    category = fields.Char(string='Categoría', readonly=True)
    relacion = fields.Char(string='Relación')
    description = fields.Char(string='Descripción')
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    fuerza_untaxed = fields.Integer(string='Fuerza Efectivo')
    amount_untaxed = fields.Float(string='Importe sin IVA')
    fuerza_total = fields.Integer(string='Fuerza Fiscal')
    amount_total = fields.Float(string='Total')

class requisitionDestajo(models.Model):
    _name = 'requisition.destajo'
    _description = 'Destajo'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    @api.depends('req_id')
    def _compute_domain_destajo(self):
        """ T0101: si el proyecto pertenece a un BLOQUE, los tipos de destajo se obtienen de la union de especialidades de TODOS los frentes del bloque; si 
        no, del type_id del proyecto. """
        for record in self:
            piecework_ids = []
            if record.req_id and record.req_id.project_id:
                project = record.req_id.project_id
                # T0145: el bloque ahora es project.blocks (Bloque → Proyecto); se conserva la unión de especialidades del bloque
                if project.block_id.block_id:
                    piecework_ids = project.block_id.block_id.lead_ids.tipo_obra_id.piecework_ids.ids
                if not piecework_ids and project.bloque:   # obras anteriores que solo traen el texto del bloque
                    bloque = self.env['project.bloque'].search([('name', '=', project.bloque)], limit=1)
                    if bloque:
                        piecework_ids = bloque.lead_ids.tipo_obra_id.piecework_ids.ids
                if not piecework_ids:
                    piecework_ids = project.type_id.piecework_ids.ids
            record.destajo_domain = json.dumps([('id', 'in', piecework_ids)])

    req_id = fields.Many2one('requisition.residents', readonly=True)
    destajo_id = fields.Many2one('project.piecework', string='Tipo de destajo')
    destajo_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_destajo)
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    fuerza = fields.Integer(string='Fuerza de trabajo del destajista')
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    croquis_id = fields.Many2many('ir.attachment', 'destajo_croquis_rel', 'destajo_id', 'attachment_id', string='Croquis')
    foto_ids = fields.Many2many('ir.attachment', 'destajo_foto_rel', 'destajo_id', 'attachment_id', string="Evidencia Fotográfica")
    cotizacion_id = fields.Many2many('ir.attachment', 'destajo_cotizacion_rel', 'destajo_id', 'attachment_id', string='Cotización o presupuesto')
    amount_total = fields.Float(string='Total', compute='_compute_amount', store=True, readonly=True)
    line_ids = fields.One2many('requisition.destajo.line', 'destajo_id')
    state = fields.Selection(related='req_id.state', string='Estatus')
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)

    _sql_constraints = [('req_partner_uniq', 'unique (req_id, partner_id)', 'Solo debe de haber un destajo por destajista')]

    @api.depends('line_ids.amount')
    def _compute_amount(self):
        for req in self:
            total = 0.0
            for line in req.line_ids:
                total += line.amount
            req.amount_total = total

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'
    

class requisitionDestajoLine(models.Model):
    _name = 'requisition.destajo.line'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Líneas de Destajo'

    @api.depends('destajo_id')
    def _compute_domain_product(self):
        for record in self:
            if record.destajo_id.req_id.id:
                req = record.destajo_id.req_id.id
            else:
                params = record._context.get('params')
                if params != None:
                    req = params.get('resId')
                else:
                    req = None
                
            req_id = record.env['requisition.residents'].search([('id','=',req)])
            sale = req_id.project_id.sudo().reinvoiced_sale_order_id
            if sale:
                ids = sale.order_line.product_id.ids
                concepto = record.env['requisition.request.concept'].search([('tipo','=','concepto'), ('project_id','=',req_id.project_id.id), 
                    ('state','=','aprobado')])
                if concepto:
                    producto = record.env['product.product'].search([('product_tmpl_id','in',concepto.product_id.ids)])
                    ids += producto.ids
                record.product_domain = json.dumps([('id', 'in', ids)])
            else:
                record.product_domain = json.dumps([('sale_ok', '=', True)])


    destajo_id = fields.Many2one('requisition.destajo', readonly=True)
    fecha = fields.Date(string='Fecha')
    product_id = fields.Many2one(comodel_name='product.product', string='Concepto', change_default=True, ondelete='restrict')
    product_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_product)
    product_template_id = fields.Many2one(comodel_name='product.template', string='Product Template', compute='_compute_product_template_id',
        search='_search_product_template_id', domain=[('sale_ok', '=', True)])
    product_uom_id = fields.Many2one(related='product_id.uom_id', depends=['product_id'], string='UdM')
    uom_id = fields.Many2one('uom.uom', string='Un a pagar')
    name = fields.Text(string='Descripcion')
    localizacion = fields.Char(string='Localización')
    ubicacion = fields.Char(string='Ubicación')
    price_unit = fields.Float(string='Precio unitario')
    largo = fields.Float(string='Largo')
    ancho = fields.Float(string='Ancho')
    alto = fields.Float(string='Alto')
    area = fields.Float(string='Área')
    volumen = fields.Float(string='Volumen')
    volumen_acum = fields.Float(string='Volumen acumulado')
    volumen_pres = fields.Float(string='Volumen presupuestado')
    volumen_ejec = fields.Float(string='Volumen por ejecutar')
    amount = fields.Float(string='Total')
    price = fields.Float(string='Precio catálogo')

    @api.onchange('fecha')
    def onchange_fecha(self):
        if self.fecha:
            if self.fecha > self.destajo_id.req_id.ffinal or self.fecha < self.destajo_id.req_id.finicio:
                raise ValidationError('La fecha capturada no esta dentro del periodo capturado')

    """Para pruebas
    @api.onchange('price_unit', 'largo', 'ancho', 'alto')
    def onchange_volumenes(self):
        if self.largo > 0 and self.ancho > 0:
            self.area = self.largo * self.ancho
            if self.alto > 0:
                self.volumen = self.area * self.alto
                self.amount = self.price_unit * self.volumen """

    @api.onchange('price_unit', 'volumen')
    def onchange_volumenes(self):
        if self.price_unit > 0 and self.volumen > 0:
            self.amount = self.price_unit * self.volumen

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]


class requisitionAcarreos(models.Model):
    _name = 'requisition.acarreos'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Acarreos'

    req_id = fields.Many2one('requisition.residents', readonly=True)
    fecha = fields.Date(string='Fecha')
    folio = fields.Char(string='Folio')
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True, 
        domain="[('is_supplier', '=', True), ('classupplier_id.name', 'ilike', 'ACARREOS')]", 
        default=lambda self: self.env['res.partner'].search([('name','=','ICD transportes, S.A. DE C.V.')]))
    description = fields.Char(string='Concepto')
    capacidad = fields.Many2one('project.capacidad', string='Capacidad', ondelete='set null')
    origen = fields.Char(string='Origen')
    destino = fields.Char(string='Destino')
    km = fields.Float(string='Km recorrido')
    price = fields.Float(string='Precio Unitario')
    qty = fields.Float(string='Cantidad')
    amount = fields.Float(string='Importe')
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)
    state = fields.Selection(related='req_id.state', string='Estatus')

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'

    @api.onchange('fecha')
    def onchange_fecha(self):
        if self.fecha:
            if self.fecha > self.req_id.ffinal or self.fecha < self.req_id.finicio:
                raise ValidationError('La fecha capturada no esta dentro del periodo capturado')

    @api.onchange('price', 'qty')
    def onchange_volumenes(self):
        if self.price > 0 and self.qty > 0:
            self.amount = self.price * self.qty


class requisitionCampamentos(models.Model):
    _name = 'requisition.campamentos'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Renta de campamentos'

    req_id = fields.Many2one('requisition.residents', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Beneficiario', tracking=True)    
    tipo_campamento_id = fields.Many2one('project.tipo.campamento', string='Tipo de campamento', tracking=True)
    product_id = fields.Many2one(comodel_name='product.product', string='Material', change_default=True, ondelete='restrict', 
        domain="[('purchase_ok', '=', True)]")
    product_template_id = fields.Many2one(comodel_name='product.template', string='Product Template', compute='_compute_product_template_id',
        search='_search_product_template_id', domain=[('purchase_ok', '=', True)])
    finicio = fields.Date(string='Fecha Inicio')
    ffinal = fields.Date(string='Fecha Fin')
    ocupacion = fields.Char(string='Capacidad')
    price = fields.Float(string='Total Renta')
    periodo = fields.Char(string='Periodo')
    deposito = fields.Char(string='Depósito en garantía')
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)
    state = fields.Selection(related='req_id.state', string='Estatus')

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'


class requisitionMaquinaria(models.Model):
    _name = 'requisition.maquinaria'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Maquinaria'

    req_id = fields.Many2one('requisition.residents', readonly=True)
    sequence = fields.Integer(string='Núm')
    partner_id = fields.Many2one('res.partner', string='Proveedor')
    maquinaria = fields.Char(string='Maquinaria/Equipo')
    tipo_maquinaria = fields.Selection([('ligera', 'Ligera'), ('pesada', 'Pesada')], string='Tipo de maquinaria', default=lambda self: self.env.context.get('default_tipo_maquinaria'))
    no_serie = fields.Char(string='Num. de Serie')
    finicio = fields.Date(string='Fecha Ingreso')
    ffinal = fields.Date(string='Fecha Salida')
    days = fields.Float(string='Días trabajados', compute='_compute_days', store=True, readonly=True)
    time_out = fields.Float(string='Tiempos muertos')
    total_days = fields.Float(string='Total días', compute='_compute_total_days', store=True, readonly=True)
    rmountly = fields.Float(string='Monto Renta Mensual')
    amount = fields.Float(string='Importe', compute='_compute_amount', store=True, readonly=True)
    justification = fields.Char(string='Justificación del tiempo muerto')
    autoriza_id = fields.Many2one('hr.employee', string='Persona que autoriza renta y precio', domain="[('state', '!=', 'baja')]")
    line_ids = fields.One2many('requisition.maquinaria.line', 'maquinaria_id', string='Desglose')
    nomina_ids = fields.One2many('requisition.maquinaria.nomina', 'maquinaria_id', string='Nómina')
    flete_ids = fields.One2many('requisition.maquinaria.flete', 'maquinaria_id', string='Fletes')
    horometro = fields.Float(string='Horometro Inicial')
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)
    state = fields.Selection(related='req_id.state', string='Estatus')
    total = fields.Float(string='Importe total', compute='_compute_total', store=True, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('tipo_maquinaria') and self.env.context.get('default_tipo_maquinaria'):
                vals['tipo_maquinaria'] = self.env.context.get('default_tipo_maquinaria')
        return super().create(vals_list)
    
    @api.depends('finicio', 'ffinal')
    def _compute_days(self):
        for req in self:
            if req.finicio and req.ffinal and req.ffinal >= req.finicio:
                req.days = (req.ffinal - req.finicio).days
            else:
                req.days = 0.0

    @api.depends('days', 'time_out')
    def _compute_total_days(self):
        for req in self:
            req.total_days = req.days - req.time_out

    @api.depends('rmountly', 'total_days')
    def _compute_amount(self):
        for req in self:
            if req.rmountly > 0 and req.total_days > 0:
                req.amount = (req.rmountly / 30) * req.total_days
            else:
                req.amount = 0.0

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'

    @api.depends('amount', 'flete_ids.amount', 'nomina_ids.salary')
    def _compute_total(self):
        for req in self:
            total = req.amount
            for x in req.nomina_ids:
                total += x.salary

            for x in req.flete_ids:
                total += x.amount

            req.total = total


class requisitionMaquinariaLine(models.Model):
    _name = 'requisition.maquinaria.line'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Desglose de uso de la maquinaria'

    maquinaria_id = fields.Many2one('requisition.maquinaria', readonly=True)
    fecha = fields.Date(string='Fecha')
    horometro = fields.Float(string='Horometro')
    hrs = fields.Float(string='Horas trabajadas')
    price = fields.Float(string='Precio litro')
    qty = fields.Float(string='Litros')
    amount = fields.Float(string='Importe')
    rendimiento = fields.Float(string='Rendimiento')
    vale = fields.Char(string='No. de vale')

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'

    @api.onchange('qty', 'price')
    def onchange_amount(self):
        if self.qty > 0 and self.price > 0:
            self.amount = self.qty * self.price

class requisitionMaquinariaNomina(models.Model):
    _name = 'requisition.maquinaria.nomina'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Nómina'

    maquinaria_id = fields.Many2one('requisition.maquinaria', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Empleado', domain=[('is_company', '=', False), ('is_employee', '=', False)])
    hourly_wage = fields.Float(string='Salario por horas')
    days = fields.Integer(string='Días trabajados')
    salary = fields.Float(string='Salario')


class requisitionMaquinariaFletes(models.Model):
    _name = 'requisition.maquinaria.flete'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Nómina'

    maquinaria_id = fields.Many2one('requisition.maquinaria', readonly=True)
    fecha = fields.Date(string='Fecha')
    amount = fields.Float(string='Importe')
    origen = fields.Char(string='Origen')
    destino = fields.Char(string='Destino')


class requisitionCash(models.Model):
    _name = 'requisition.cash'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Caja Chica'

    @api.depends('req_id')
    def _compute_domain_obra(self):
        for record in self:
            if record.req_id:
                lista = []
                if self.env.user.has_group('requisition_residents.group_requisition_admin'):
                    projects = self.env['project.project'].search([('stage_id.name','!=','Cancelada')])
                    for x in projects:
                        lista.append(x.id)
                else:
                    residentes = self.env['project.residents'].search([('resident_id','=',record.req_id.employee_id.id)])
                    for x in residentes:
                        lista.append(x.project_id.id)

                record.project_domain = json.dumps([('id', 'in', lista)])


    req_id = fields.Many2one('requisition.residents', readonly=True)
    project_id = fields.Many2one('project.project', string='Obra')
    project_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_obra)
    product_id = fields.Many2one(comodel_name='product.product', string='Elemento', change_default=True, ondelete='restrict', 
        domain="[('purchase_ok', '=', True)]")
    product_template_id = fields.Many2one(comodel_name='product.template', string='Product Template', compute='_compute_product_template_id',
        search='_search_product_template_id', domain=[('purchase_ok', '=', True)])
    fecha = fields.Date(string='Fecha')
    partner_id = fields.Many2one('res.partner', string='Proveedor')
    amount = fields.Float(string='Monto Gasto')
    categoria = fields.Many2one('product.tipo.insumo', string='Categoría')
    type_comp = fields.Selection(selection=[('tiq','Tiquet'), ('fact','Factura'), ('rem','Nota de remisión')],
        string='Tipo de comprobación', default='tiq', tracking=True)
    reference = fields.Char(string='Referencia')
    comp = fields.Boolean(string='Comprobación')
    observaciones = fields.Char(string='Observaciones')
    foto = fields.Binary(string='Foto')
    foto_name = fields.Char(string='Nombre de la foto del comprobante')
    state = fields.Selection(related='req_id.state', string='Estatus')

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]

    @api.onchange('fecha')
    def onchange_fecha(self):
        if self.fecha:
            finicio = self.req_id.finicio - relativedelta(months=1)
            if self.fecha > self.req_id.ffinal or self.fecha < finicio:
                raise ValidationError('La fecha capturada no esta dentro del periodo capturado')

    @api.onchange('amount')
    def onchange_amount(self):
        if self.amount:
            if self.amount >= 2000.0:
                self.amount = 0.0
                raise ValidationError('El importe capturado rebasa los limites. Favor de solicitar una orden de compra.')

    # Falta agregar la validación de que la línea no exista en otra requisición, una vez que se tengan ejemplos de captura


class requisitionFuel(models.Model):
    _name = 'requisition.fuel'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Combustible'

    req_id = fields.Many2one('requisition.residents', readonly=True)
    product_id = fields.Many2one(comodel_name='product.product', string='Elemento', change_default=True, ondelete='restrict', 
        domain="[('purchase_ok', '=', True), ('default_code', '=', 'C00001')]")
    product_template_id = fields.Many2one(comodel_name='product.template', string='Product Template', compute='_compute_product_template_id',
        search='_search_product_template_id', domain=[('purchase_ok', '=', True)])
    partner_id = fields.Many2one('res.partner', string='Proveedor', domain=[('is_supplier', '=', True)])
    reference = fields.Char(string='Factura')
    observaciones = fields.Char(string='Observaciones')
    amount = fields.Float(string='Monto Gasto', compute='_compute_amount', store=True, readonly=True)
    comprobantes_ids = fields.Many2many(comodel_name='ir.attachment', string='Comprobantes')
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)
    line_ids = fields.One2many('requisition.fuel.line', 'fuel_id')

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'

    @api.depends('line_ids.amount')
    def _compute_amount(self):
        for req in self:
            total = 0.0
            for line in req.line_ids:
                total += line.amount
            req.amount = total


class requisitionFuelLine(models.Model):
    _name = 'requisition.fuel.line'
    _description = 'Desglose de uso de combustible'

    fuel_id = fields.Many2one('requisition.fuel', readonly=True)
    equipo = fields.Char(string='Unidad')
    amount = fields.Float(string='Importe')


class requisitionNomina(models.Model):
    _name = 'requisition.nomina'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Nómina'

    req_id = fields.Many2one('requisition.residents', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Empleado')
    job_id = fields.Many2one('hr.job', string='Puesto')
    salary = fields.Float(string='Salario')
    observaciones = fields.Char(string='Observaciones')

    @api.onchange('employee_id')
    def onchange_employee(self):
        if self.employee_id:
            self.job_id = self.employee_id.job_id


class requisitionOther(models.Model):
    _name = 'requisition.other'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Otros gastos'

    @api.depends('req_id')
    def _compute_domain_product(self):
        for record in self:
            record.product_domain = json.dumps([('sale_ok', '=', True)])

    req_id = fields.Many2one('requisition.residents', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Contacto')
    product_id = fields.Many2one(comodel_name='product.product', string='Concepto', change_default=True, ondelete='restrict')
    product_domain = fields.Char(readonly=True, store=False, compute=_compute_domain_product)
    product_template_id = fields.Many2one(comodel_name='product.template', string='Product Template', compute='_compute_product_template_id',
        search='_search_product_template_id', domain=[('sale_ok', '=', True)])
    account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria', tracking=True, ondelete='restrict', copy=False)
    type_pay = fields.Char(string='Tipo de pago', compute='_compute_type_pay', store=True, readonly=True)
    amount = fields.Float(string='Importe')

    @api.depends('product_id')
    def _compute_product_template_id(self):
        for line in self:
            line.product_template_id = line.product_id.product_tmpl_id

    def _search_product_template_id(self, operator, value):
        return [('product_id.product_tmpl_id', operator, value)]

    @api.onchange('employee_id')
    def onchange_employee(self):
        if self.employee_id:
            self.job_id = self.employee_id.job_id

    @api.depends('account_id')
    def _compute_type_pay(self):
        for req in self:
            if req.account_id:
                if req.account_id.type_pay == 'fiscal':
                    req.type_pay = 'FISCAL'
                else:
                    req.type_pay = 'EFECTIVO'
            else:
                req.type_pay = 'EFECTIVO'        


class requisitionWeekly(models.Model):
    _name = 'requisition.weekly'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Requisiciones Semanales'

    name = fields.Char(string='Nombre')
    finicio = fields.Date(string='Periodo Inicial')
    amount_total = fields.Float(string='Total Adeudo', compute='_compute_amount', store=True, readonly=True)
    amount_pago = fields.Float(string='Total Pago', compute='_compute_amount', store=True, readonly=True)
    line_ids = fields.One2many('requisition.weekly.line', 'weekly_id', string='Resumen')
    reqres_ids = fields.One2many('requisition.residents', 'rweekly_id', string='Requisición Residente')
    state = fields.Selection(selection=[('draft','Borrador'), ('rev','Revisión'), ('apr','Aprobado'), ('done', 'Pagado')],
        string='Estatus', default='draft', tracking=True)

    @api.depends('line_ids.adeudo', 'line_ids.importe')
    def _compute_amount(self):
        for req in self:
            total, pago = 0.0, 0.0
            for line in req.line_ids:
                total += line.adeudo
                if line.aprobado:
                    pago += line.adeudo
                else:
                    pago += line.importe
            req.amount_total = total
            req.amount_pago = pago

    def action_send_rev(self):
        self.write({'state': 'rev'})

    def action_confirm(self):
        if not self.env.user.has_group('requisition_residents.group_requisition_authorize'):
            raise UserError('El usuario no tiene las facultades para realizar esta acción')

        for rec in self.line_ids:
            """if not rec.aprobado and rec.importe == 0.0:
                raise ValidationError('El registro del concepto %s no esta aprobado, favor de revisar'% rec.concepto) """
            if not rec.aprobado and rec.importe != 0.0 and rec.importe > rec.adeudo:
                raise ValidationError('El registro del concepto %s tiene un importe mayor al aprobado, favor de revisar'% rec.concepto)

        self.write({'state': 'apr'})

    def action_pay(self):
        self.env.cr.execute('''SELECT accountbank_id, balance, now()::date fecha, STRING_AGG(rwl.concepto, ',') concepto, 
                SUM(CASE WHEN aprobado IS True THEN adeudo ELSE importe END) importe
            FROM requisition_weekly_line rwl JOIN requisition_bank_account rba ON rwl.accountbank_id = rba.id 
            WHERE rwl.weekly_id = ''' + str(self.id) + ' GROUP BY 1, 2, 3')
        saldo = self.env.cr.dictfetchall()
        for rec in saldo:
            if rec['importe'] > rec['balance']:
                cuenta = self.env['requisition.bank.account'].search([('id','=',rec['accountbank_id'])])
                raise UserError('El saldo de %s la cuenta %s no es suficiente para realizar este pago' % (rec['balance'], cuenta.res_partner_bank.acc_number))

        for rec in saldo:
            adeudo_lines = []
            cuenta = self.env['requisition.bank.account'].search([('id','=',rec['accountbank_id'])])
            cta_line = self.env['requisition.bank.movements'].create({'fecha': rec['fecha'], 'debit': 0.0, 'credit': rec['importe'], 'origen': self.name, 
                'concepto': rec['concepto'], 'reqw_id': self.id, 'mov_id': cuenta.id})

            for ad in self.line_ids.filtered(lambda u: u.accountbank_id.id == cuenta.id):
                if ad.aprobado:
                    importe = ad.adeudo
                else:
                    importe = ad.importe

                if importe != 0.0:
                    if ad.cash_id:
                        ade_line = self.env['requisition.petty.cash.line'].create({'fecha': rec['fecha'], 'project_id': ad.project_id.id, 'debit': importe, 
                            'credit': 0.0, 'concepto': ad.concepto, 'origen': self.name, 'reqw_id': self.id, 'movcta_id': cta_line.id, 
                            'petty_id': ad.cash_id.petty_id.id, 'reqres_id': ad.debt_id.reqres_id.id, 'type_pay': ad.type_pay})
                    else:
                        ade_line = self.env['requisition.debt.line'].create({'fecha': rec['fecha'], 'project_id': ad.project_id.id, 'debit': 0.0, 
                            'credit': importe, 'concepto': ad.concepto, 'origen': self.name, 'reqw_id': self.id, 'movcta_id': cta_line.id, 
                            'req_id': ad.debt_id.req_id.id, 'reqres_id': ad.debt_id.reqres_id.id, 'type_pay': ad.type_pay})
            self.write({'state': 'done'})


class requisitionWeeklyLine(models.Model):
    _name = 'requisition.weekly.line'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Movimientos'
    _order = 'company_id asc, project_id asc, id asc'

    weekly_id = fields.Many2one('requisition.weekly', readonly=True)
    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    project_id = fields.Many2one('project.project', string='Obra')
    concepto = fields.Char(string='Concepto')
    partner_id = fields.Many2one('res.partner', string='Proveedor')
    supplier_id = fields.Many2one('requisition.debt', string='Edo. cuenta')
    origen = fields.Char(string='Origen')
    fuerza = fields.Integer(string='Fuerza de trabajo')
    type_pay = fields.Char(string='Forma de pago')
    adeudo = fields.Float(string='Adeudo')
    aprobado = fields.Boolean(string='Adeudo aprobado', default=False)
    importe = fields.Float(string='Abono', default='0.0')
    comentarios = fields.Char(string='Comentarios')
    account_dest = fields.Many2one('res.partner.bank', string='Cuenta a depositar', tracking=True, ondelete='restrict', copy=False)
    accountbank_id = fields.Many2one('requisition.bank.account', string='Cuenta bancaria', domain="[('obsolete', '=', False)]")
    debt_id = fields.Many2one('requisition.debt.line', string='Linea de adeudo')
    cash_id = fields.Many2one('requisition.petty.cash.line', string='Linea de adeudo')
    state = fields.Selection(related='weekly_id.state', string='Estatus')
