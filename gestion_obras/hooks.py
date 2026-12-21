# -*- coding: utf-8 -*-

DOCUMENTOS = {
    'doc_csf': 'Constancia de Situación Fiscal (CSF)', 'doc_opinion_cumplimiento': 'Opinión de Cumplimiento',
    'doc_acta_constitutiva': 'Acta Constitutiva', 'doc_estado_cuenta': 'Estado de cuenta bancario', 'doc_repse': 'REPSE',
    'doc_csf_infonavit': 'CSF Infonavit', 'doc_siroc': 'SIROC', 'doc_retencion_isr': 'Comprobantes de Retención de ISR',
    'doc_programa_seguridad': 'Programa de Seguridad y Salud', 'doc_fianzas': 'Fianzas (cumplimiento y vicios ocultos)',
}
TIPOS = {'tipo_suministro': 'Suministro', 'tipo_subcontrato': 'Subcontrato'}
PLANES = {'plan_n2_frente': 'N2 FRENTE', 'plan_n3_partida': 'N3 PARTIDA', 'plan_n4_concepto': 'N4 CONCEPTO', 'plan_n5_insumo': 'N5 INSUMO'}
DOMINIOS = ('purchase_order', 'bill', 'timesheet', 'stock_picking', 'stock_move')


# T0120: usuarios de la matriz de autorizaciones (por usuario de Odoo; Ignacio y Carlos Curiel por nombre cuando tengan usuario)
USUARIOS_MATRIZ = {
    'group_tc_budget_control': {'logins': ['yperez', 'jesau', 'amedina'], 'nombres': []},
    'group_tc_contracts_manager': {'logins': ['sdelrio', 'scortes'], 'nombres': []},
    # Nombre completo: 'IGNACIO%CURIEL' también coincidiría con CARLOS IGNACIO CURIEL y lo haría Director General
    'group_tc_director_operativo': {'logins': [], 'nombres': ['CARLOS IGNACIO CURIEL']},
    'group_tc_director_general': {'logins': [], 'nombres': ['IGNACIO JAVIER CURIEL']},
}
# Grupos de la versión anterior y el nivel que los sustituye
GRUPOS_ANTERIORES = {'group_aprobacion_tecnica': 'group_tc_budget_control', 'group_activar_contrato': 'group_tc_director_operativo',
                     'group_aprobacion_direccion': 'group_tc_director_operativo'}


def asignar_matriz_autorizaciones(env):
    # Asigna los usuarios a su nivel. Solo agrega: nunca quita a nadie de un grupo.
    Users = env['res.users'].with_context(active_test=False)
    for xmlid, quien in USUARIOS_MATRIZ.items():
        grupo = env.ref(f'gestion_obras.{xmlid}')
        usuarios = Users.search([('login', 'in', quien['logins']), ('active', '=', True)])
        for patron in quien['nombres']:
            usuarios |= Users.search([('name', '=ilike', f'{patron}%'), ('share', '=', False), ('active', '=', True)])
        if usuarios:
            grupo.write({'users': [(4, u.id) for u in usuarios]})
    # El Administrador es quien registra hoy los pagos a proveedores: queda en Nivel 1 para no dejar sin quién autorizarlos
    env.ref('gestion_obras.group_tc_director_general').write({'users': [(4, env.ref('base.user_admin').id)]})
    for anterior, nuevo in GRUPOS_ANTERIORES.items():
        viejo = env.ref(f'gestion_obras.{anterior}', raise_if_not_found=False)
        if viejo and viejo.users:
            env.ref(f'gestion_obras.{nuevo}').write({'users': [(4, u.id) for u in viejo.users]})


def aplicar_consolidacion_compras(env):
    """T0135: estados nuevos de la requisición y umbral de dirección. Lo usa la instalación."""
    migrar_estados_requisiciones(env)
    # Regla 5: su umbral es el parámetro 'Aprobación de Dirección' de Compras > Ajustes (T0145, inicial $100,000). Aquí solo se ajusta la
    # aprobación nativa en dos pasos de instalaciones nuevas: la validación dispara cuando la orden pasa a 'Por aprobar', que solo existe con la
    # aprobación de órdenes en dos pasos (Compras > Ajustes > Aprobación de órdenes) a partir de ese monto
    env['res.company'].search([]).write({'po_double_validation': 'two_step', 'po_double_validation_amount': 100000.0})


def migrar_estados_requisiciones(env):
    """T0135: las requisiciones con estados del proceso anterior pasan a los nuevos. Idempotente. La usan la instalación y la migración
    18.0.1.5.0 (no toca ninguna configuración)."""
    cr = env.cr
    # Estados nuevos de la requisición: Enviado -> En Autorización; Aprobado (ya con cotizaciones) -> Enviado a Compras
    cr.execute("UPDATE requisition_materials SET state = 'in_approval' WHERE state = 'send'")
    cr.execute("UPDATE requisition_materials SET state = 'sent_purchase' WHERE state = 'aprobado'")
    # Las requisiciones que generaron sus cotizaciones con el proceso anterior no quedan pendientes de consolidar
    cr.execute("""UPDATE requisition_materials_line l SET atendida_anterior = TRUE FROM requisition_materials r
                  WHERE r.id = l.req_id AND r.state = 'sent_purchase' AND l.atendida_anterior IS NOT TRUE
                  AND EXISTS (SELECT 1 FROM purchase_order po WHERE po.materials_id = r.id)""")
    env['requisition.materials.line'].search([])._compute_pendiente_cotizar()


def crear_funcion_carga_presupuesto(cr):
    """T110: función SQL carga_presupuesto (la usa sales_presupuesto.py). Antes solo se creaba en migraciones: en una instalación nueva
    (producción) no existía. Única definición: la llaman post_init_hook y la migración 18.0.1.4.0."""
    cr.execute('''CREATE OR REPLACE FUNCTION public.carga_presupuesto(integer, integer, integer)
 RETURNS text
 LANGUAGE plpgsql
AS $function$

DECLARE    
    
    sale ALIAS FOR $1;
    lead ALIAS FOR $2;
    usuario ALIAS FOR $3;
    baseid INTEGER;
    presupuesto FLOAT;
    preoperativoid INTEGER;
    obraid INTEGER;
    analiticaid INTEGER;
    companyid INTEGER;
    oportunidad CHARACTER VARYING;
    idkontrol INTEGER;
   
BEGIN
    SELECT id, presupuesto INTO baseid, presupuesto FROM gestion_obra_presupuesto_base WHERE LEAD_ID = lead AND STATE = 'win'; 
    SELECT id INTO preoperativoid FROM gestion_obra_presupuesto_preoperativo WHERE LEAD_ID = lead;
    SELECT id, company_id INTO obraid, companyid FROM project_project WHERE LEAD_ID = lead;
    SELECT analytic_id, coalesce(nombre_interno, name) INTO analiticaid, oportunidad FROM crm_lead WHERE ID = lead; 
    
    INSERT INTO gestion_obra_presupuesto (CREATE_UID, WRITE_UID, CREATE_DATE, WRITE_DATE, OBRA_ID, PREOPERATIVO_ID, ANALYTIC_ID, STATE, BASE_ID, NAME, 
        COMPANY_ID, MONTO_BASE_ORIGINAL)
         VALUES (usuario, usuario, NOW(), NOW(), obraid, preoperativoid, analiticaid, 'draft', baseid, oportunidad, companyid, presupuesto)
    RETURNING ID INTO idkontrol;

    INSERT INTO gestion_obra_partida (CREATE_UID, WRITE_UID, CREATE_DATE, WRITE_DATE, PRESUPUESTO_ID, BUDGET_ID, CONCEPT_ID, PRODUCT_ID, cantidad_base,
        precio_unitario_base, monto_total_partida, indirecto, financiamiento, utilidad, adicionales, basico, sequence, cantidad_concepto)
    select usuario, usuario, NOW(), NOW(), idkontrol, partida, concept_id, pp.id, col4::float, col6::float, col7::float, indirectos, financiamiento, 
        utilidad, adicionales, basicos,row_number() over (order by partida, concept_id, pp.id) as consecutivo, cantconc::float
  from (select po.project_id, po.opportunity_id , pbi.id partida, ccl.concept_id, ce.product_tmpl_id, ccl.col4, ccl.col6, ccl.col7, ccl.indirectos, 
       ccl.financiamiento, ccl.utilidad, ccl.adicionales, '' Basicos, ccl2.col4 cantconc
  from sale_order po join crm_combo_line ccl on po.opportunity_id = ccl.lead_id 
                     join crm_concept_line ccl2 on po.opportunity_id = ccl2.lead_id and ccl.concept_id = ccl2.concept_id 
                     join product_budget_item pbi on ccl2.col8 = pbi.code
                     left join catalogo_equivalencia ce on po.opportunity_id = ce.lead_id and ccl.col1 = ce.codigo_externo 
 where po.id = sale and not exists (select * from crm_basico_relacion cbr where ccl.col1 = cbr.col1 and po.opportunity_id = cbr.lead_id)
union all
select po.project_id, po.opportunity_id , pbi.id partida, ccl.concept_id, ce.product_tmpl_id, cbl.col4 precio, cbl.col5 cantidad, cbl.col6 total, 
       ccl.indirectos, ccl.financiamiento, ccl.utilidad, ccl.adicionales, cbl.basico, ccl2.col4 cantconc
  from sale_order po join crm_combo_line ccl on po.opportunity_id = ccl.lead_id 
                     join crm_concept_line ccl2 on po.opportunity_id = ccl2.lead_id and ccl.concept_id = ccl2.concept_id 
                     join product_budget_item pbi on ccl2.col8 = pbi.code
                     join crm_basico_line cbl on po.opportunity_id = cbl.lead_id and ccl.col1 = cbl.basico
                     left join catalogo_equivalencia ce on po.opportunity_id = ce.lead_id and cbl.col1 = ce.codigo_externo 
 where po.id = sale and exists (select * from crm_basico_relacion cbr where ccl.col1 = cbr.col1 and po.opportunity_id = cbr.lead_id) 
   and not exists (select * from crm_basico_relacion cbr where cbl.col1 = cbr.col1 and po.opportunity_id = cbr.lead_id)
union all
select po.project_id, po.opportunity_id , pbi.id partida, ccl.concept_id, ce.product_tmpl_id, cbl2.col4, cbl2.col5, cbl2.col6, ccl.indirectos, 
       ccl.financiamiento, ccl.utilidad, ccl.adicionales, cbl2.basico, ccl2.col4 cantconc
  from sale_order po join crm_combo_line ccl on po.opportunity_id = ccl.lead_id 
                     join crm_concept_line ccl2 on po.opportunity_id = ccl2.lead_id and ccl.concept_id = ccl2.concept_id 
                     join product_budget_item pbi on ccl2.col8 = pbi.code
                     join crm_basico_line cbl on po.opportunity_id = cbl.lead_id and ccl.col1 = cbl.basico
                     join crm_basico_line cbl2 on po.opportunity_id = cbl.lead_id and cbl.col1 = cbl2.basico
                     left join catalogo_equivalencia ce on po.opportunity_id = ce.lead_id and cbl2.col1 = ce.codigo_externo 
 where po.id = sale and exists (select * from crm_basico_relacion cbr where ccl.col1 = cbr.col1) 
   and exists (select * from crm_basico_relacion cbr where cbl.col1 = cbr.col1)
   and not exists (select * from crm_basico_relacion cbr where cbl2.col1 = cbr.col1)
 order by 3, 4, 11, 6) as t1 left JOIN product_product pp ON t1.product_tmpl_id = pp.product_tmpl_id;

    INSERT INTO gestion_obra_kontrol_insumo (PRESUPUESTO_ID, TIPO_INSUMO_ID, IMPORTE, INDIRECTO, FINANCIAMIENTO, UTILIDAD, ADICIONALES, 
        CREATE_UID, WRITE_UID, CREATE_DATE, WRITE_DATE, MONTO_MODIFICACIONES, TOTAL)
    SELECT idkontrol, tipo_insumo_id, importe, (importe * (indirecto/100)), (importe * (financiamiento/100)), (importe * (utilidad/100)), 
           (importe * (adicionales/100)), usuario, usuario, NOW(), NOW(), 0, 
           importe + (importe * (indirecto/100)) + (importe * (financiamiento/100)) + (importe * (utilidad/100)) +(importe * (adicionales/100))
      FROM (SELECT pt.tipo_insumo_id, indirecto, financiamiento, utilidad, adicionales, sum(cantidad_concepto * monto_total_partida) IMPORTE
      FROM gestion_obra_partida gop JOIN product_product pp ON gop.PRODUCT_ID = pp.id JOIN product_template pt ON pp.product_tmpl_id = pt.id 
     WHERE presupuesto_id = idkontrol GROUP BY 1, 2, 3, 4, 5) as t1;

    UPDATE gestion_obra_presupuesto_preoperativo SET project_id = obraid WHERE id = preoperativoid;

    UPDATE gestion_obra_presupuesto gop SET monto_presupuesto_control = t1.presupuesto 
      FROM (SELECT presupuesto_id, sum(importe) + sum(indirecto) + sum(financiamiento) + sum(utilidad) + sum(adicionales) presupuesto 
              FROM gestion_obra_kontrol_insumo goki WHERE goki.PRESUPUESTO_ID = idkontrol GROUP BY 1) as t1
     WHERE gop.ID = t1.presupuesto_id;

    UPDATE account_analytic_account SET presupuesto_control_id = idkontrol WHERE ID = analiticaid;
     
    RETURN 'OK';
END;
    $function$ ; ''')


def post_init_hook(env):
    asignar_matriz_autorizaciones(env)
    aplicar_consolidacion_compras(env)
    crear_funcion_carga_presupuesto(env.cr)


"""def adoptar_kontrol(env):
    # T0110: deja los planes N1-N5 y la obligatoriedad de N1 a nombre de gestion_obras sin duplicar nada.
    cr = env.cr
    # 1) Lo que ya instalaron analytic_kontrol o project_extra (versiones anteriores de T0110) cambia de dueño
    nombres = list(PLANES) + [f'regla_n1_{d}' for d in DOMINIOS] + ['cuenta_hospital_n1', 'cuenta_hospital_n2_f1', 'cuenta_hospital_n3_a21',
        'field_project_task__frente_account_id', 'field_project_task__partida_account_id', 'view_task_form_partida_analitica', 'view_task_list_partida_analitica']
    cr.execute('''UPDATE ir_model_data SET module = 'gestion_obras'
                   WHERE module IN ('project_extra', 'analytic_kontrol') AND name = ANY(%s)
                     AND name NOT IN (SELECT name FROM ir_model_data WHERE module = 'gestion_obras')''', (nombres,))
    env.registry.clear_cache()  # los xml_id cambiaron por SQL: que env.ref no use lo que tenía en caché
    # 2) El plan 'Project' pasa a ser N1 OBRA en todos los idiomas (conserva sus cuentas y movimientos). Va aquí y no en XML: su xml_id es noupdate en analytic y un -u no lo reescribe.
    n1 = env.ref('analytic.analytic_plan_projects')
    for lang in env['res.lang'].search([]).mapped('code'):
        n1.with_context(lang=lang).write({'name': 'N1 OBRA', 'description': 'Proyecto / Obra'})
    # 3) Lo capturado a mano con el mismo nombre se adopta
    IMD = env['ir.model.data']
    adoptar = [(xmlid, env['account.analytic.plan'].search([('name', '=', nombre), ('parent_id', '=', False)], order='id', limit=1)) for xmlid, nombre in PLANES.items()]
    adoptar += [(f'regla_n1_{d}', env['account.analytic.applicability'].search([('analytic_plan_id', '=', n1.id), ('business_domain', '=', d)], order='id', limit=1)) for d in DOMINIOS]
    for xmlid, registro in adoptar:
        if registro and not env.ref(f'gestion_obras.{xmlid}', raise_if_not_found=False):
            IMD.create({'module': 'gestion_obras', 'name': xmlid, 'model': registro._name, 'res_id': registro.id, 'noupdate': True}) """


def pre_init_hook(env):
    #Adopta los documentos y tipos de contratista capturados a mano con el mismo nombre, para no duplicarlos al instalar.
    # adoptar_kontrol (T0110) quedó comentada: los planes N1-N5 ya no los instala gestion_obras; llamarla hacía fallar toda instalación
    # nueva con NameError (hallazgo 21-dic-2026).
    IMD = env['ir.model.data']

    def adoptar(xmlid, registro):
        if registro and not IMD.search_count([('module', '=', 'gestion_obras'), ('name', '=', xmlid)]):
            IMD.create({'module': 'gestion_obras', 'name': xmlid, 'model': registro._name, 'res_id': registro.id, 'noupdate': True})

    Doc = env['project.docsrequeridos'].with_context(active_test=False)
    for xmlid, nombre in DOCUMENTOS.items():
        adoptar(xmlid, Doc.search([('nombre_archivo', '=ilike', nombre), ('model_id.model', '=', 'res.partner')], order='active desc, id', limit=1))
    Tipo = env['partner.contractor.type'].with_context(active_test=False)
    for xmlid, nombre in TIPOS.items():
        tipo = Tipo.search([('name', '=ilike', nombre)], order='active desc, id', limit=1)
        adoptar(xmlid, tipo)
        # los datos los vuelven requeridos: si estaban como no requeridos chocaría la validación de documentos repetidos
        nuestros = IMD.search([('module', '=', 'gestion_obras'), ('model', '=', 'project.docsrequeridos')]).mapped('res_id')
        if tipo and tipo.docto_noreq_ids.filtered(lambda d: d.id in nuestros):
            tipo.docto_noreq_ids = [(3, i) for i in nuestros if i in tipo.docto_noreq_ids.ids]
