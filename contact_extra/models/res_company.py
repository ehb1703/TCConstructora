# -*- coding: utf-8 -*-
import logging
import re
from datetime import date
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError

_logger = logging.getLogger(__name__)

# T0113: RFC genéricos del SAT (público en general y extranjeros)
RFC_GENERICOS = ('XAXX010101000', 'XEXX010101000')
# Campos que Odoo escribe solo (no son una edición del usuario): no disparan la validación fiscal
CAMPOS_SISTEMA = {'supplier_rank', 'customer_rank', 'message_bounce', 'partner_latitude', 'partner_longitude', 'date_localization', 'partner_gid', 'additional_info'}

class respartnerCurp(models.Model):
    _inherit = 'res.partner'

    curp = fields.Char(string='CURP')
    nacionalidad = fields.Char(string='Nacionalidad')
    is_supplier = fields.Boolean(string='Es proveedor')
    is_customer = fields.Boolean(string='Es cliente')
    is_afianzadora = fields.Boolean(string='Es afianzadora', default=False)
    is_employee = fields.Boolean(string='Es empleado', default=False)
    clasification = fields.Selection(selection=[('gob','Gubernamental'),('priv','Privado'),('int','Interno')],
        string='Clasificación', default='gob')
    typesupplier_id = fields.Many2one('partner.type.supplier', string='Tipo de Proveedor', tracking=True)
    classupplier_id = fields.Many2one('partner.classification.supplier', string='Clasificación del Proveedor', tracking=True)
    nature_supplier_id = fields.Many2one('partner.nature.supplier', string='Naturaleza del Proveedor', tracking=True)
    area_em = fields.Char(string='Zona Geográfica', tracking=True)
    soporte_ids = fields.Many2many(comodel_name='ir.attachment', string="Documentos fiscales")
    responsable_id = fields.Many2one('res.partner', string='Responsable', tracking=True)
    apaterno = fields.Char(string='Apellido Paterno', tracking=True)
    amaterno = fields.Char(string='Apellido Materno', tracking=True)
    nombre = fields.Char(string='Nombre(s)', tracking=True)
    country_id = fields.Many2one('res.country', string='País', default=lambda self: self.env.company.country_id)
    status_cfdi = fields.Boolean(string='Estatus CFDI', compute='_compute_status_cfdi', store=True,
        help='Solo proveedores: RFC con el largo de su tipo de persona (12 moral, 13 física), código postal de 5 dígitos y régimen fiscal de 3 dígitos.')

    def copy(self, default=None):
        raise UserError('No está permitido duplicar contactos.')

    @api.depends('is_supplier', 'is_company', 'vat', 'zip', 'l10n_mx_edi_fiscal_regime')
    def _compute_status_cfdi(self):
        for record in self:
            if not record.is_supplier:
                record.status_cfdi = False
                continue
            rfc = (record.vat or '').strip()
            cp = (record.zip or '').strip()
            regimen = record.l10n_mx_edi_fiscal_regime or ''
            record.status_cfdi = (len(rfc) == (12 if record.is_company else 13)
                and len(cp) == 5 and cp.isascii() and cp.isdigit()
                and len(regimen) == 3 and regimen.isascii() and regimen.isdigit())

    @api.model
    def _build_vat_error_message(self, country_code, wrong_vat, record_label):
        # Mensaje de RFC inválido con el formato de México (el estándar muestra un ejemplo con prefijo MX).
        if country_code != 'mx':
            return super()._build_vat_error_message(country_code, wrong_vat, record_label)
        capturado = len((wrong_vat or '').strip())
        contacto = '' if 'False' in record_label else ' para %s' % record_label
        return '\n' + _(
            'El RFC [%(rfc)s]%(contacto)s no es válido (capturó %(largo)s caracteres).\n'
            'Formato del RFC en México, sin guiones ni espacios:\n'
            '- Persona moral (Empresa), 12 caracteres: 3 letras + 6 dígitos de la fecha de constitución (AAMMDD) + 3 de homoclave. Ejemplo: GDE561231GR8\n'
            '- Persona física (Persona), 13 caracteres: 4 letras + 6 dígitos de la fecha de nacimiento (AAMMDD) + 3 de homoclave. Ejemplo: GODE561231GR8',
            rfc=wrong_vat, contacto=contacto, largo=capturado)

    @api.model
    def default_get(self, fields_list):
        """ Override para forzar las cuentas contables correctas al crear un nuevo contacto. 
            Odoo 18 busca por ID ASC lo que hace que tome cuentas obsoletas con ID menor. """
        res = super().default_get(fields_list)
        if 'property_account_receivable_id' in fields_list:
            account_rec = self.env['account.account'].search([('account_type', '=', 'asset_receivable'), ('deprecated', '=', False), 
                ('code', 'not ilike', '.00.')], limit=1, order='code')
            if account_rec:
                res['property_account_receivable_id'] = account_rec.id
            else:
                _logger.warning("contact_extra: No se encontró la cuenta para default receivable.")
        if 'property_account_payable_id' in fields_list:
            account_pay = self.env['account.account'].search([('account_type', '=', 'liability_payable'), ('deprecated', '=', False), 
                ('code', 'not ilike', '.00.')], limit=1, order='code')
            if account_pay:
                res['property_account_payable_id'] = account_pay.id
            else:
                _logger.warning("contact_extra: No se encontró la cuenta para default payable.")
        return res

    @api.constrains('curp')
    def _check_curp(self):
        for record in self:
            if record.curp:
                if len(record.curp) != 18:
                    raise ValidationError(_('El CURP debe de tener 18 caracteres'))

    @api.onchange('apaterno', 'amaterno', 'nombre')
    def onchange_name(self):
        name, paterno, materno, nombre = '', '', '', ''
        if not self.is_company:
            if self.apaterno:
                paterno = self.apaterno
            if self.amaterno:
                materno = self.amaterno
            if self.nombre:
                nombre = self.nombre
            self.name = nombre + ' ' + paterno + ' ' + materno
        else:
            self.name = self.nombre

    @api.model_create_multi
    def create(self, vals_list):
        is_company = self.env.context.get('is_company')
        vat = self.env.context.get('vat')
        if not vat and is_company:
            raise ValidationError('El campo de RFC es requerido para el tipo de persona capturado')

        for vals in vals_list:
            if vals.get('vat'):
                vals['vat'] = vals['vat'].strip().upper()
        partners = super().create(vals_list)
        partners._check_datos_fiscales_sat()
        return partners


    def write(self, values):
        if values.get('vat'):
            values['vat'] = values['vat'].strip().upper()
        res = self._write_contacto(values)
        # T0113: cualquier edición del usuario exige los datos fiscales del SAT (opción B), aunque no toque RFC, CP ni régimen
        if self._es_edicion_usuario(values):
            self._check_datos_fiscales_sat()
        return res

    @api.model
    def _es_edicion_usuario(self, values):
        # False si solo se archiva o Odoo escribe campos internos (rangos, rebotes de correo, chatter).
        campos = set(values) - CAMPOS_SISTEMA
        if 'active' in campos and not values['active']:
            return False
        return bool(campos) and not any(f.startswith(('message_', 'activity_', 'signup_')) for f in campos)

    def _write_contacto(self, values):
        if len(self) != 1: return super().write(values)
        if 'is_company' in values:
            is_company = values.get('is_company')
        else:
            is_company = self.is_company

        if 'vat' in values:
            vat = values.get('vat')
        else:
            vat = self.vat

        if is_company and not vat and self._es_edicion_usuario(values):
            raise ValidationError('El campo de RFC es requerido para el tipo de persona capturado')

        if any(field in values for field in ['name', 'vat', 'curp']):
            empleado = self.env['hr.employee'].search([('work_contact_id', 'in', self.ids)])
            if empleado:
                if 'name' in values:
                    if values.get('name') != self.name:
                        empleado.with_context(syncing_info=True).update({'name': values.get('name'), 'legal_name': values.get('name')})
                        empleado.resource_id.update({'name': values.get('name')})
                if 'curp' in values and not self.env.context.get('syncing_info'):
                    if values.get('curp') != self.curp:
                        empleado.update({'l10n_mx_curp': values.get('curp')})
                if 'vat' in values and not self.env.context.get('syncing_info'):
                    if values.get('vat') != self.vat:
                        empleado.with_context(syncing_info=True).update({'l10n_mx_rfc': values.get('vat')})
        return super().write(values)


    def _requiere_datos_fiscales(self):
        # Proveedores y clientes (personas físicas y morales) activos; no las direcciones o contactos hijos de una empresa.
        self.ensure_one()
        return (self.is_supplier or self.is_customer) and self.active and not self.parent_id

    @api.model
    def _rfc_valido_sat(self, rfc, es_moral):
        # Estructura del SAT: moral 3 letras y física 4 + fecha AAMMDD válida + 3 de homoclave.
        if rfc in RFC_GENERICOS:
            return True
        coincide = re.fullmatch((r'[A-ZÑ&]{3}' if es_moral else r'[A-ZÑ&]{4}') + r'(\d{2})(\d{2})(\d{2})[A-Z0-9]{3}', rfc or '')
        if not coincide:
            return False
        anio, mes, dia = (int(x) for x in coincide.groups())
        for siglo in (1900, 2000):
            try:
                date(siglo + anio, mes, dia)
                return True
            except ValueError:
                continue
        return False

    def _check_datos_fiscales_sat(self):
        for partner in self.filtered(lambda p: p._requiere_datos_fiscales()):
            es_moral = partner.is_company
            faltantes = []
            rfc = partner.vat or ''
            if not rfc:
                faltantes.append('RFC')
            elif not self._rfc_valido_sat(rfc, es_moral):
                faltantes.append(f'RFC válido: {rfc} no cumple el formato del SAT para persona {"moral (12" if es_moral else "física (13"} caracteres: '
                                 f'{"3" if es_moral else "4"} letras + fecha AAMMDD + 3 de homoclave, en mayúsculas y sin espacios)')
            cp = (partner.zip or '').strip()
            if not cp:
                faltantes.append('Código postal')
            elif (not partner.country_id or partner.country_id.code == 'MX') and not re.fullmatch(r'\d{5}', cp):
                faltantes.append(f'Código postal válido: {cp} debe tener 5 dígitos')
            if not partner.l10n_mx_edi_fiscal_regime:
                faltantes.append('Régimen fiscal')
            if faltantes:
                raise ValidationError(_('No se puede guardar %(contacto)s (persona %(tipo)s). Para proveedores y clientes el SAT requiere:\n- %(faltantes)s',
                                        contacto=partner.display_name, tipo='moral' if es_moral else 'física', faltantes='\n- '.join(faltantes)))

    @api.depends('vat', 'company_id', 'company_registry')
    def _compute_same_vat_partner_id(self):
        for partner in self:
            partner_id = partner._origin.id
            Partner = self.with_context(active_test=False).sudo()
            domain = [('vat', '=', partner.vat), ('vat', 'not in', ['XAXX010101000', 'XEXX010101000']), ('active', '=', True)]
            if partner.company_id:
                domain += [('company_id', 'in', [False, partner.company_id.id])]
            if partner_id:
                domain += [('id', '!=', partner_id), '!', ('id', 'child_of', partner_id)]

            should_check_vat = partner.vat and len(partner.vat) != 1
            partner.same_vat_partner_id = should_check_vat and not partner.parent_id and Partner.search(domain, limit=1)
            domain = [('company_registry', '=', partner.company_registry), ('company_id', 'in', [False, partner.company_id.id]),]
            if partner_id:
                domain += [('id', '!=', partner_id), '!', ('id', 'child_of', partner_id)]
            partner.same_company_registry_partner_id = bool(partner.company_registry) and not partner.parent_id and Partner.search(domain, limit=1)


class rescompanyContacts(models.Model):
    _inherit = 'res.company'
    
    incorporation_date = fields.Date(string='Fecha de constitución')
    bank_account_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria Principal', tracking=True, ondelete='restrict', copy=False)
    bank_accounts_id = fields.Many2one('res.partner.bank', string='Cuenta Bancaria Secundaria', tracking=True, ondelete='restrict', copy=False)
        #check_company=True, domain="[('partner_id','=', partner_id.company_id.partner_id)]")
    responsable_id = fields.Many2one('res.partner', string='Responsable', tracking=True)
    taxpayer_id = fields.Many2one('company.type.taxpayer', string='Tipo de Contribuyente', tracking=True)
    area_em = fields.Char(string='Zona Geográfica', tracking=True)


class companyLegalRepresentative(models.Model):
    _name = 'company.legal.representative'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'representante_id'
    _description = 'Representante Legal'

    company_id = fields.Many2one('res.company', string='Empresa')
    representante_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    vat = fields.Char(string='RFC', compute='_compute_representante', readonly=True)
    curp = fields.Char(string='CURP', compute='_compute_representante', readonly=True)
    cargo = fields.Selection(selection=[('rp','Representante Legal'), ('dg','Director General'), ('au','Administrador Unico')],
        string='Cargo', default='rp', tracking=True)
    appointment_date = fields.Date(string='Fecha de nombramiento')
    term_date = fields.Date(string='Vigencia del cargo')
    legal_powers = fields.Char(string='Facultades legales')
    notario = fields.Char(string='Instrumento legal que respalda')
    soporte_ids = fields.Many2many(comodel_name='ir.attachment', string="Documentación soporte")
    observaciones = fields.Char(string='Observaciones')
    state = fields.Selection(selection=[('activo','Activo'), ('sustituido','Sustituido'), ('revocado','Revocado')],
        string='Estado Actual', default='activo', tracking=True)

    @api.onchange('representante_id')
    def _compute_representante(self):
        for record in self:
            if record.representante_id.vat != None:
                record.vat = record.representante_id.vat
            if record.representante_id.curp != None:
                record.curp = record.representante_id.curp

    def action_sustituir(self):
        self.state = 'sustituido'

    def action_revocar(self):
        self.state = 'revocado'


class companyPartners(models.Model):
    _name = 'company.partners'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'partner_id'
    _description = 'Socios'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    vat = fields.Char(string='RFC', compute='_compute_partners', readonly=True)
    curp = fields.Char(string='CURP', compute='_compute_partners', readonly=True)
    is_company = fields.Char(string='Tipo de persona', compute='_compute_partners', readonly=True)
    nacionalidad = fields.Char(string='Nacionalidad', compute='_compute_partners', readonly=True)
    porcentaje = fields.Float(string='porcentaje de participación')
    appointment_date = fields.Date(string='Fecha de nombramiento')
    soporte_ids = fields.Many2many(comodel_name='ir.attachment', string="Documentación soporte")
    observaciones = fields.Char(string='Observaciones')
    state = fields.Selection(selection=[('activo','Activo'), ('inactivo','Inactivo'), ('retirado','Retirado')],
        string='Estado Actual', default='activo', tracking=True)

    @api.onchange('partner_id')
    def _compute_partners(self):
        for record in self:
            if record.partner_id.vat != None:
                record.vat = record.partner_id.vat
            if record.partner_id.curp != None:
                record.curp = record.partner_id.curp
            if record.partner_id.is_company != None:
                record.is_company = record.partner_id.is_company
            if record.partner_id.nacionalidad != None:
                record.nacionalidad = record.partner_id.nacionalidad

    def action_inactivar(self):
        self.state = 'inactivo'

    def action_retirar(self):
        self.state = 'retirado'


class companyLegalProxy(models.Model):
    _name = 'company.legal.proxy'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'partner_id'
    _description = 'Apoderado legal'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    vat = fields.Char(string='RFC', compute='_compute_partners', readonly=True)
    curp = fields.Char(string='CURP', compute='_compute_partners', readonly=True)
    power = fields.Selection(selection=[('gral','General'), ('admin','Administrativo'), ('judicial','Judicial'), ('especial','Especial')],
        string='Tipo de poder', default='gral', tracking=True)
    faculties = fields.Char(string='Alcance del poder')
    grant_date = fields.Date(string='Fecha de otorgamiento')
    term_date = fields.Date(string='Vigencia del poder')
    notario = fields.Char(string='Instrumento legal que respalda')
    soporte_ids = fields.Many2many(comodel_name='ir.attachment', string="Documentación soporte")
    observaciones = fields.Char(string='Observaciones')
    state = fields.Selection(selection=[('activo','Activo'), ('inactivo','Inactivo'), ('vencido','Vencido')],
        string='Estado Actual', default='activo', tracking=True)

    @api.onchange('partner_id')
    def _compute_partners(self):
        for record in self:
            if record.partner_id.vat != None:
                record.vat = record.partner_id.vat
            if record.partner_id.curp != None:
                record.curp = record.partner_id.curp

    def action_inactivar(self):
        self.state = 'inactivo'

    def action_vencer(self):
        self.state = 'vencido'


class companyPublicRecord(models.Model):
    _name = 'company.public.record'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'folio'
    _description = 'Registro Público'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    folio = fields.Char(string='Nombre', tracking=True)
    registration_date = fields.Date(string='Fecha de Registro')
    type = fields.Selection(
        selection=[('const','Constitución de Sociedades mercantiles (SA. , S. de R.L., etc.)'), ('insc','Inscripción de poderes notariales'),
            ('mod','Modificaciones estatutarias (cambio de domicilio, objeto social, capital)'), ('compra','Compra-venta de inmuebles'),
            ('fusion','Fusión, escisión o liquidación de sociedades'), ('cont', 'Inscripción de contratos de garantía (hipotecas, fideicomisos).')],
        string='Tipo de trámite', tracking=True)
    docto_ids = fields.Many2many(comodel_name='ir.attachment', string="Actas")
    observaciones = fields.Char(string='Observaciones')
    active = fields.Boolean(string='Activo', default=True)


class companyAssembly(models.Model):
    _name = 'company.assembly'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'folio'
    _description = 'Asamblea'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    folio = fields.Char(string='Nombre', tracking=True)
    registration_date = fields.Date(string='Fecha de Registro')
    type = fields.Selection(
        selection=[('const','Constitución de la sociedad o asociación (asamblea constitutiva).'), ('aprob','Aprobación de estados financieros.'),
            ('mod','Modificación de estatutos sociales.'), ('nomb','Nombramiento o remoción de administradores, comisarios o representantes.')],
        string='Tipo de trámite', tracking=True)
    docto_ids = fields.Many2many(comodel_name='ir.attachment', string="Actas")
    observaciones = fields.Char(string='Observaciones')
    active = fields.Boolean(string='Activo', default=True)


class companyEmployerRegistration(models.Model):
    _name = 'company.employer.registration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'folio'
    _description = 'Registro Patronal'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    folio = fields.Char(string='Nombre', tracking=True)
    registration_date = fields.Date(string='Fecha de Registro')
    type = fields.Selection(
        selection=[('alta','Alta como patrón ante el IMSS.'), ('inicio','Inicio de operaciones con personal subordinado.'),
        ('const','Constitución de una empresa con empleados.'), ('reg','Registro de sucursales o centros de trabajo adicionales.'),
        ('mod','Modificación de datos patronales (domicilio, razón social, régimen fiscal).')],
        string='Tipo de trámite', tracking=True)
    docto_ids = fields.Many2many(comodel_name='ir.attachment', string="Actas")
    observaciones = fields.Char(string='Observaciones')
    active = fields.Boolean(string='Activo', default=True)


class companyCommissar(models.Model):
    _name = 'company.commissar'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'partner_id'
    _description = 'Comisario'

    company_id = fields.Many2one('res.company', string='Empresa', tracking=True)
    partner_id = fields.Many2one('res.partner', string='Nombre', tracking=True)
    vat = fields.Char(string='RFC', compute='_compute_partners', readonly=True)
    curp = fields.Char(string='CURP', compute='_compute_partners', readonly=True)
    observaciones = fields.Char(string='Observaciones')
    active = fields.Boolean(string='Activo', default=True)

    @api.onchange('partner_id')
    def _compute_partners(self):
        for record in self:
            if record.partner_id.vat != None:
                record.vat = record.partner_id.vat
            if record.partner_id.curp != None:
                record.curp = record.partner_id.curp
