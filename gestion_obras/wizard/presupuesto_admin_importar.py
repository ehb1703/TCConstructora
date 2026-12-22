# -*- coding: utf-8 -*-
# T0139: carga a inicio de año de los importes ANUALES del Presupuesto Administrativo con una plantilla generada por Odoo (decisión de
# Max, 22-dic-2026). El reparto por departamento se captura en el formulario. Valida todo el archivo: con un solo error no escribe nada.
import base64
import io
import openpyxl
from markupsafe import Markup
from openpyxl.styles import Font, PatternFill
from odoo import fields, models, _
from odoo.exceptions import UserError

from ..models.seguridad import NIVEL_4, exigir_nivel

HOJA = 'PRESUPUESTO'
COLUMNAS = ['GRUPO', 'CODIGO', 'INSUMO', 'H/P', 'IMPORTE ANUAL']


class PresupuestoAdminImportar(models.TransientModel):
    _name = 'gestion.presupuesto.admin.importar'
    _description = 'Importar importes anuales del Presupuesto Administrativo'

    presupuesto_id = fields.Many2one('gestion.presupuesto.admin', string='Presupuesto', required=True, readonly=True)
    archivo = fields.Binary(string='Archivo (plantilla de Odoo)')
    archivo_nombre = fields.Char(string='Nombre del archivo')
    resultado = fields.Html(string='Resultado', readonly=True, sanitize=False)

    def _reabrir(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'new',
                'name': _('Importar importes anuales')}

    def action_descargar_plantilla(self):
        self.ensure_one()
        libro = openpyxl.Workbook()
        hoja = libro.active
        hoja.title = HOJA
        hoja.append(COLUMNAS)
        for celda in hoja[1]:
            celda.font = Font(bold=True, color='FFFFFF')
            celda.fill = PatternFill('solid', fgColor='1F4E78')
        actuales = {l.product_id.id: l for l in self.presupuesto_id.insumo_ids}
        insumos = self.env['product.template'].search([('presupuesto_administrativo', '=', True)], order='default_code')
        for p in insumos:
            linea = actuales.get(p.id)
            hoja.append([p.categoria_insumo_id.codigo, p.default_code, p.name, linea.base_presupuesto if linea else None,
                         linea.importe_anual if linea else None])
        for col, ancho in zip('ABCDE', (10, 10, 60, 6, 16)):
            hoja.column_dimensions[col].width = ancho
        buf = io.BytesIO()
        libro.save(buf)
        adjunto = self.env['ir.attachment'].create({'name': 'Plantilla_presupuesto_administrativo_%s.xlsx' % self.presupuesto_id.ejercicio,
                                                    'datas': base64.b64encode(buf.getvalue()), 'res_model': self._name, 'res_id': self.id,
                                                    'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=true' % adjunto.id, 'target': 'self'}

    def _leer(self):
        if not self.archivo:
            raise UserError(_('Seleccione el archivo llenado con la plantilla.'))
        if not (self.archivo_nombre or '').lower().endswith(('.xlsx', '.xlsm')):
            raise UserError(_('El archivo debe ser Excel (.xlsx) generado con "Descargar plantilla".'))
        try:
            libro = openpyxl.load_workbook(io.BytesIO(base64.b64decode(self.archivo)), data_only=True, read_only=True)
        except Exception:
            raise UserError(_('El archivo no es un Excel (.xlsx) válido.'))
        if HOJA not in libro.sheetnames:
            raise UserError(_('El archivo no usa la plantilla: falta la hoja "%s". Descárguela con "Descargar plantilla".') % HOJA)
        filas = list(libro[HOJA].iter_rows(values_only=True))
        encabezado = [str(v or '').strip().upper() for v in (filas[0] if filas else [])][:len(COLUMNAS)]
        if encabezado != COLUMNAS:
            raise UserError(_('Los encabezados deben ser exactamente: %s') % ' | '.join(COLUMNAS))
        return filas[1:]

    def action_importar(self):
        self.ensure_one()
        exigir_nivel(self.env, NIVEL_4, 'importar el Presupuesto Administrativo')
        pres = self.presupuesto_id
        pres._exigir_borrador()
        insumos = {(p.default_code or '').strip().upper(): p
                   for p in self.env['product.template'].search([('presupuesto_administrativo', '=', True)])}
        errores, listos, vistos = [], [], {}
        for n, fila in enumerate(self._leer(), 2):
            grupo, codigo, _nombre, hp, importe = (list(fila) + [None] * 5)[:5]
            codigo = str(codigo or '').strip().upper()
            if not codigo and importe in (None, ''):
                continue
            if importe in (None, ''):
                continue   # insumo de la plantilla sin importe: no entra a este presupuesto
            producto = insumos.get(codigo)
            if not producto:
                errores.append((n, 'CODIGO', _('"%s" no es un insumo administrativo del catálogo.') % codigo))
                continue
            if codigo in vistos:
                errores.append((n, 'CODIGO', _('El código se repite en el renglón %s.') % vistos[codigo]))
                continue
            vistos[codigo] = n
            try:
                monto = float(importe)
            except (TypeError, ValueError):
                errores.append((n, 'IMPORTE ANUAL', _('"%s" no es un importe.') % importe))
                continue
            if monto < 0:
                errores.append((n, 'IMPORTE ANUAL', _('El importe no puede ser negativo.')))
                continue
            hp = str(hp or '').strip().upper() or False
            if hp and hp not in ('H', 'P'):
                errores.append((n, 'H/P', _('Use H (histórico) o P (base cero), o déjelo vacío.')))
                continue
            listos.append((producto, hp, monto))
        if errores:
            filas = Markup('').join(Markup('<tr><td>%s</td><td>%s</td><td>%s</td></tr>') % e for e in errores)
            self.resultado = Markup('<div class="alert alert-danger">No se importó nada: %s error(es). Corrija el archivo e impórtelo de nuevo.</div>'
                                    '<table class="table table-sm"><thead><tr><th>Renglón</th><th>Columna</th><th>Problema</th></tr></thead>'
                                    '<tbody>%s</tbody></table>') % (len(errores), filas)
            return self._reabrir()
        if not listos:
            raise UserError(_('El archivo no trae ningún importe anual.'))
        actuales = {l.product_id.id: l for l in pres.insumo_ids}
        nuevos = actualizados = 0
        for producto, hp, monto in listos:
            linea = actuales.get(producto.id)
            if linea:
                linea.write({'importe_anual': monto, 'base_presupuesto': hp})
                actualizados += 1
            else:
                self.env['gestion.presupuesto.admin.insumo'].create({'presupuesto_id': pres.id, 'product_id': producto.id,
                                                                     'importe_anual': monto, 'base_presupuesto': hp})
                nuevos += 1
        pres._message_log(body=_('Importes anuales importados (%(a)s): %(n)s nuevos, %(u)s actualizados. Total anual: %(t)s.',
                                 a=self.archivo_nombre, n=nuevos, u=actualizados, t=f'{pres.monto_anual:,.2f}'))
        self.write({'archivo': False, 'resultado': Markup(
            '<div class="alert alert-success">Importación terminada: %s insumos nuevos y %s actualizados. Total anual: %s. '
            'Capture el reparto por departamento y presione <b>Prorratear</b>.</div>') % (nuevos, actualizados, f'{pres.monto_anual:,.2f}')})
        return self._reabrir()
