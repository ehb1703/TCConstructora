# -*- coding: utf-8 -*-
# T0139: carga a inicio de año de los importes ANUALES del Presupuesto Administrativo con una plantilla generada por Odoo (decisión de
# Max, 22-dic-2026): un renglón por insumo administrativo y una columna por departamento de la empresa (como el Excel de TC).
# Valida todo el archivo: con un solo error no escribe nada.
import base64
import io
import openpyxl
from markupsafe import Markup
from openpyxl.styles import Font, PatternFill
from odoo import fields, models, _
from odoo.exceptions import UserError

from ..models.seguridad import NIVEL_4, exigir_nivel

HOJA = 'PRESUPUESTO'
FIJAS = ['GRUPO', 'CODIGO', 'INSUMO', 'H/P']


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

    def _departamentos(self):
        empresa = self.presupuesto_id.company_id
        return self.env['hr.department'].search([('company_id', 'in', [empresa.id, False])], order='name')

    def action_descargar_plantilla(self):
        self.ensure_one()
        deps = self._departamentos()
        libro = openpyxl.Workbook()
        hoja = libro.active
        hoja.title = HOJA
        hoja.append(FIJAS + [d.name.upper() for d in deps])
        for celda in hoja[1]:
            celda.font = Font(bold=True, color='FFFFFF')
            celda.fill = PatternFill('solid', fgColor='1F4E78')
        actuales = {(l.product_id.id, l.department_id.id): l for l in self.presupuesto_id.insumo_ids}
        for p in self.env['product.template'].search([('presupuesto_administrativo', '=', True)], order='default_code'):
            hp = next((l.base_presupuesto for (pid, _d), l in actuales.items() if pid == p.id and l.base_presupuesto), None)
            hoja.append([p.categoria_insumo_id.codigo, p.default_code, p.name, hp]
                        + [actuales[(p.id, d.id)].importe_anual if (p.id, d.id) in actuales else None for d in deps])
        hoja.column_dimensions['C'].width = 50
        buf = io.BytesIO()
        libro.save(buf)
        adjunto = self.env['ir.attachment'].create({'name': 'Plantilla_presupuesto_administrativo_%s.xlsx' % self.presupuesto_id.ejercicio.name,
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
        encabezado = [str(v or '').strip().upper() for v in (filas[0] if filas else [])]
        if encabezado[:len(FIJAS)] != FIJAS:
            raise UserError(_('Las primeras columnas deben ser exactamente: %s') % ' | '.join(FIJAS))
        return encabezado[len(FIJAS):], filas[1:]

    def action_importar(self):
        self.ensure_one()
        exigir_nivel(self.env, NIVEL_4, 'importar el Presupuesto Administrativo')
        pres = self.presupuesto_id
        pres._exigir_borrador()
        columnas, filas = self._leer()
        por_nombre = {d.name.strip().upper(): d for d in self._departamentos()}
        errores, listos, vistos = [], [], {}
        deps = []
        vistos_col = set()
        for n, titulo in enumerate(columnas):
            if not titulo:
                deps.append(None)
                continue
            if titulo in vistos_col:
                errores.append((1, titulo, _('La columna del departamento "%s" está repetida.') % titulo))
                deps.append(None)
                continue
            vistos_col.add(titulo)
            dep = por_nombre.get(titulo)
            if not dep:
                errores.append((1, titulo, _('"%s" no es un departamento de la empresa %s.') % (titulo, pres.company_id.name)))
            deps.append(dep)
        insumos = {(p.default_code or '').strip().upper(): p
                   for p in self.env['product.template'].search([('presupuesto_administrativo', '=', True)])}
        for n, fila in enumerate(filas, 2):
            fila = list(fila) + [None] * (len(FIJAS) + len(deps))
            codigo = str(fila[1] or '').strip().upper()
            importes = fila[len(FIJAS):len(FIJAS) + len(deps)]
            if not any(v not in (None, '') for v in importes):
                continue   # insumo de la plantilla sin importes: no entra a este presupuesto
            producto = insumos.get(codigo)
            if not producto:
                errores.append((n, 'CODIGO', _('"%s" no es un insumo administrativo del catálogo.') % codigo))
                continue
            if codigo in vistos:
                errores.append((n, 'CODIGO', _('El código se repite en el renglón %s.') % vistos[codigo]))
                continue
            vistos[codigo] = n
            hp = str(fila[3] or '').strip().upper() or False
            if hp and hp not in ('H', 'P'):
                errores.append((n, 'H/P', _('Use H (histórico) o P (base cero), o déjelo vacío.')))
                continue
            for dep, valor, titulo in zip(deps, importes, columnas):
                if valor in (None, '') or dep is None:
                    continue
                try:
                    monto = float(valor)
                except (TypeError, ValueError):
                    errores.append((n, titulo, _('"%s" no es un importe.') % valor))
                    continue
                if monto < 0:
                    errores.append((n, titulo, _('El importe no puede ser negativo.')))
                    continue
                listos.append((producto, dep, hp, monto))
        if errores:
            tabla = Markup('').join(Markup('<tr><td>%s</td><td>%s</td><td>%s</td></tr>') % e for e in errores)
            self.resultado = Markup('<div class="alert alert-danger">No se importó nada: %s error(es). Corrija el archivo e impórtelo de nuevo.</div>'
                                    '<table class="table table-sm"><thead><tr><th>Renglón</th><th>Columna</th><th>Problema</th></tr></thead>'
                                    '<tbody>%s</tbody></table>') % (len(errores), tabla)
            return self._reabrir()
        if not listos:
            raise UserError(_('El archivo no trae ningún importe anual.'))
        actuales = {(l.product_id.id, l.department_id.id): l for l in pres.insumo_ids}
        nuevos = actualizados = 0
        Insumo = self.env['gestion.presupuesto.admin.insumo']
        for producto, dep, hp, monto in listos:
            linea = actuales.get((producto.id, dep.id))
            if linea:
                linea.write({'importe_anual': monto, 'base_presupuesto': hp})
                actualizados += 1
            else:
                Insumo.create({'presupuesto_id': pres.id, 'product_id': producto.id, 'department_id': dep.id, 'importe_anual': monto,
                               'base_presupuesto': hp})
                nuevos += 1
        pres._message_log(body=_('Importes anuales importados (%(a)s): %(n)s nuevos, %(u)s actualizados. Base: %(t)s.',
                                 a=self.archivo_nombre, n=nuevos, u=actualizados, t=f'{pres.monto_base:,.2f}'))
        self.write({'archivo': False, 'resultado': Markup(
            '<div class="alert alert-success">Importación terminada: %s importes nuevos y %s actualizados (insumo × departamento). Base anual: %s. '
            'Presione <b>Prorratear</b>.</div>') % (nuevos, actualizados, f'{pres.monto_base:,.2f}')})
        return self._reabrir()
