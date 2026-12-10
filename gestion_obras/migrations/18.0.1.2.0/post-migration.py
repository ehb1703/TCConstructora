# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api, _

def update_data(cr):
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
        CREATE_UID, WRITE_UID, CREATE_DATE, WRITE_DATE, MONTO_MODIFICACIONES, TOTAL, MONTO_CONTROL)
    SELECT idkontrol, tipo_insumo_id, importe, (importe * (indirecto/100)), (importe * (financiamiento/100)), (importe * (utilidad/100)), 
           (importe * (adicionales/100)), usuario, usuario, NOW(), NOW(), 0, 
           importe + (importe * (indirecto/100)) + (importe * (financiamiento/100)) + (importe * (utilidad/100)) +(importe * (adicionales/100)), 
           importe + (importe * (indirecto/100)) + (importe * (financiamiento/100)) + (importe * (utilidad/100)) +(importe * (adicionales/100))
      FROM (SELECT pt.tipo_insumo_id, indirecto, financiamiento, utilidad, adicionales, sum(cantidad_concepto * monto_total_partida) IMPORTE
      FROM gestion_obra_partida gop JOIN product_product pp ON gop.PRODUCT_ID = pp.id JOIN product_template pt ON pp.product_tmpl_id = pt.id 
     WHERE presupuesto_id = idkontrol GROUP BY 1, 2, 3, 4, 5) as t1;

    UPDATE gestion_obra_presupuesto_preoperativo SET project_id = obraid WHERE id = preoperativoid;

    UPDATE gestion_obra_presupuesto gop SET monto_presupuesto_control = t1.presupuesto 
      FROM (SELECT presupuesto_id, sum(importe) + sum(indirecto) + sum(financiamiento) + sum(utilidad) + sum(adicionales) presupuesto 
              FROM gestion_obra_kontrol_insumo goki WHERE goki.PRESUPUESTO_ID = idkontrol GROUP BY 1) as t1
     WHERE gop.ID = t1.presupuesto_id;
     
    RETURN 'OK';
END;
    $function$ ; ''')


def migrate(cr, version):
    if not version:
        return
    update_data(cr)
