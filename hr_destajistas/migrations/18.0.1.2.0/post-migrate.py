# -*- coding: utf-8 -*-
"""T0140.
- R6: cada persona (empleado o destajista) recibe su primer periodo en el historial de modalidades, desde su primera fecha conocida
  (inicio del primer contrato, de la primera obra asignada o, en su defecto, el alta de la ficha).
- R6 paso 4: en Requisiciones -> Destajo el campo Nombre ya solo ofrece contactos destajistas; los contactos que ya cobraban destajo
  (82 líneas a 32 contactos en pruebas, ninguno marcado) quedan marcados como destajistas para no interrumpir los pagos (decisión de TC)."""


def migrate(cr, version):
    cr.execute("""
        INSERT INTO hr_modalidad_laboral (employee_id, partner_id, tipo_personal, fecha_inicio, numero, motivo, create_uid, create_date, write_uid, write_date)
        SELECT e.id, e.work_contact_id, e.tipo_personal,
               COALESCE((SELECT min(c.date_start) FROM hr_contract c WHERE c.employee_id = e.id),
                        (SELECT min(o.fecha_inicio) FROM hr_employee_obra o WHERE o.employee_id = e.id),
                        e.create_date::date),
               e.registration_number, 'PERIODO INICIAL (REGISTRADO AL INSTALAR T0140)', 1, now(), 1, now()
          FROM hr_employee e
         WHERE NOT EXISTS (SELECT 1 FROM hr_modalidad_laboral m WHERE m.employee_id = e.id)""")
    cr.execute("""
        UPDATE res_partner p SET es_destajista = TRUE
         WHERE p.es_destajista IS NOT TRUE AND p.id IN (SELECT DISTINCT partner_id FROM requisition_destajo WHERE partner_id IS NOT NULL)""")
