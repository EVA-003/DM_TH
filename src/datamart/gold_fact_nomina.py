# -*- coding: utf-8 -*-
"""
Capa Gold: Generación del Datamart Dimensional de Gestión de Nómina Mensual.
Integra colaboradores con la Sábana de Conceptos de Buk (Comisiones y Horas Extras).
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import logging
from datetime import datetime
import pandas as pd
import numpy as np

from config.settings import SILVER_DIR, GOLD_DIR
from config.mapping_rules import (
    PORCENTAJES_PRESTACIONALES,
    TOPE_PARAFISCALES_10_SMMLV_2026,
    SALARIO_MINIMO_INTEGRAL_2026,
    FACTOR_IBC_INTEGRAL,
)

logger = logging.getLogger("GoldDatamart")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


class GoldNominaDatamart:
    def __init__(self):
        self.silver_dir = SILVER_DIR
        self.gold_dir = GOLD_DIR

    def generate_monthly_fact(self, year: int = 2026, month: int = 7, cutoff_date: str = None) -> pd.DataFrame:
        logger.info(f"Generando Datamart Gold para el período: {year}-{month:02d}...")
        
        silver_emp_path = self.silver_dir / "silver_employees.parquet"
        if not silver_emp_path.exists():
            from src.processing.silver_employees import SilverEmployeesProcessor
            SilverEmployeesProcessor().process()
        
        df_emp = pd.read_parquet(silver_emp_path)

        if not cutoff_date:
            import calendar
            _, last_day = calendar.monthrange(year, month)
            cutoff_date = f"{year}-{month:02d}-{last_day:02d}"

        cutoff_dt = pd.to_datetime(cutoff_date)
        start_month_dt = pd.to_datetime(f"{year}-{month:02d}-01")

        # Población activa en el mes
        df_emp["fecha_ingreso_dt"] = pd.to_datetime(df_emp["fecha_ingreso"], errors="coerce")
        df_emp["fecha_retiro_dt"] = pd.to_datetime(df_emp["fecha_retiro"], errors="coerce")

        cond_ingreso = df_emp["fecha_ingreso_dt"].isna() | (df_emp["fecha_ingreso_dt"] <= cutoff_dt)
        cond_retiro = df_emp["fecha_retiro_dt"].isna() | (df_emp["fecha_retiro_dt"] >= start_month_dt)

        # Excluir registros de agencias temporales en Buk (JIRO S.A.S / 'No aplica' con salario $0)
        # ya que el personal temporal se incorpora con su salario real y 10% administración desde silver_temporales.
        cond_no_jiro = ~df_emp["empresa_nombre"].astype(str).str.contains("JIRO", case=False, na=False)
        cond_salario_valido = df_emp["salario_base"].fillna(0.0) > 0.0

        df_activos = df_emp[cond_ingreso & cond_retiro & cond_no_jiro & cond_salario_valido].copy()
        # Preservar contratos por colaborador y razón social (evitar descartar contratos duales ART MODE / MAS SAS)
        dedup_subset = ["colaborador_id"] if "colaborador_id" in df_activos.columns else ["documento", "empresa_nombre"]
        df_activos = df_activos.drop_duplicates(subset=dedup_subset, keep="last")

        df_activos["periodo_anio"] = year
        df_activos["periodo_mes"] = month
        df_activos["periodo_corte"] = cutoff_date

        # Cruzar con Sábana de Conceptos si existe
        concepts_path = self.silver_dir / "silver_payroll_concepts.parquet"
        if concepts_path.exists():
            df_concepts = pd.read_parquet(concepts_path)
            df_activos = df_activos.merge(df_concepts, on="documento", how="left")
            df_activos["comisiones"] = df_activos["comisiones"].fillna(0.0)
            df_activos["horas_extras"] = df_activos["horas_extras"].fillna(0.0)
            df_activos["cantidad_horas_extras"] = df_activos["cantidad_horas_extras"].fillna(0.0)
            df_activos["auxilio_transporte"] = df_activos["auxilio_transporte"].fillna(0.0)
            df_activos["auxilio_rodamiento"] = df_activos.get("auxilio_rodamiento", pd.Series(0.0, index=df_activos.index)).fillna(0.0)
            df_activos["auxilio_transporte_extralegal"] = df_activos.get("auxilio_transporte_extralegal", pd.Series(0.0, index=df_activos.index)).fillna(0.0)
            df_activos["otros_devengados"] = df_activos["otros_devengados"].fillna(0.0)
        else:
            df_activos["comisiones"] = 0.0
            df_activos["horas_extras"] = 0.0
            df_activos["cantidad_horas_extras"] = 0.0
            df_activos["auxilio_transporte"] = 0.0
            df_activos["auxilio_rodamiento"] = 0.0
            df_activos["auxilio_transporte_extralegal"] = 0.0
            df_activos["otros_devengados"] = 0.0

        df_activos["administracion_temporal"] = 0.0

        # Incorporar Personal Temporal (EST) con vinculación en el mes
        temp_path = self.silver_dir / "silver_temporales.parquet"
        if temp_path.exists():
            df_temp = pd.read_parquet(temp_path)
            df_temp["fi_dt"] = pd.to_datetime(df_temp["fecha_ingreso"], errors="coerce")
            df_temp["fr_dt"] = pd.to_datetime(df_temp["fecha_retiro"], errors="coerce")
            
            # Incluir activos o retirados en el mismo mes consultado
            cond_temp_activo = df_temp["estado"] == "ACTIVO"
            cond_temp_retiro_mes = df_temp["fr_dt"].between(start_month_dt, cutoff_dt)
            df_temp_activos = df_temp[cond_temp_activo | cond_temp_retiro_mes].copy()
            
            if not df_temp_activos.empty:
                df_temp_activos["tipo_contrato"] = "Obra o Labor"
                df_temp_activos["tarifa_arl_pct"] = 0.02436
                df_temp_activos["periodo_anio"] = year
                df_temp_activos["periodo_mes"] = month
                df_temp_activos["periodo_corte"] = cutoff_date
                df_temp_activos["comisiones"] = 0.0
                df_temp_activos["horas_extras"] = 0.0
                df_temp_activos["cantidad_horas_extras"] = 0.0
                df_temp_activos["auxilio_rodamiento"] = 0.0
                df_temp_activos["auxilio_transporte_extralegal"] = 0.0
                df_temp_activos["auxilio_transporte"] = np.where(df_temp_activos["salario_base"] <= 3501810, 249095.0, 0.0)
                df_temp_activos["administracion_temporal"] = (df_temp_activos["salario_base"] * 0.10).round(2)
                df_temp_activos["otros_devengados"] = 0.0
                df_temp_activos["clasificacion_mano_obra"] = np.where(
                    df_temp_activos["area_nombre"].astype(str).str.contains("Planta|Corte|Costura", case=False, na=False),
                    "Directa",
                    "Indirecta"
                )
                # Filtrar temporales que no estén ya como directos y asignar ID único para no colapsar en drop_duplicates
                direct_docs = set(df_activos["documento"].astype(str))
                df_temp_activos = df_temp_activos[~df_temp_activos["documento"].astype(str).isin(direct_docs)].copy()
                df_temp_activos = df_temp_activos.drop_duplicates(subset=["documento"], keep="first")
                if "colaborador_id" in df_activos.columns:
                    df_temp_activos["colaborador_id"] = pd.Series(
                        range(9000000, 9000000 + len(df_temp_activos)), index=df_temp_activos.index
                    )
                df_activos = pd.concat([df_activos, df_temp_activos], ignore_index=True)

        # Totales devengados reales
        df_activos["total_devengado"] = (
            df_activos["salario_base"] +
            df_activos["comisiones"] +
            df_activos["horas_extras"] +
            df_activos["auxilio_rodamiento"] +
            df_activos["auxilio_transporte_extralegal"] +
            df_activos["otros_devengados"]
        ).round(2)

        # Identificar Salario Integral (Art. 132 CST: Rango Salarial Buk o >= 13 SMMLV 2026 = $22,761,765)
        rango_col = df_activos["rango_salarial"].astype(str) if "rango_salarial" in df_activos.columns else pd.Series("", index=df_activos.index)
        es_integral_col = df_activos["es_salario_integral"].fillna(False).astype(bool) if "es_salario_integral" in df_activos.columns else pd.Series(False, index=df_activos.index)
        es_integral = (
            es_integral_col |
            rango_col.str.contains("integral", case=False, na=False) |
            (df_activos["salario_base"].fillna(0.0) >= SALARIO_MINIMO_INTEGRAL_2026)
        )
        df_activos["es_salario_integral"] = es_integral

        # Base IBC Seguridad Social y Parafiscales: 70% en Salario Integral, 100% en Ordinario
        ibc_base = np.where(es_integral, df_activos["total_devengado"] * FACTOR_IBC_INTEGRAL, df_activos["total_devengado"])

        # Provisiones y Cargas Prestacionales de ley sobre devengado real
        # Salario Integral: NO liquida Cesantías, Intereses sobre Cesantías ni Prima (ya incluidos en el 30% prestacional);
        # SÍ liquida Vacaciones (100% del salario), Seguridad Social (70% IBC) y Parafiscales Caja + ICBF + SENA (70% IBC).
        df_activos["provision_cesantias"] = np.where(
            es_integral, 0.0, (df_activos["total_devengado"] * PORCENTAJES_PRESTACIONALES["cesantias"])
        ).round(2)
        df_activos["provision_intereses_cesantias"] = np.where(
            es_integral, 0.0, (df_activos["total_devengado"] * PORCENTAJES_PRESTACIONALES["intereses_cesantias"])
        ).round(2)
        df_activos["provision_prima"] = np.where(
            es_integral, 0.0, (df_activos["total_devengado"] * PORCENTAJES_PRESTACIONALES["prima_servicios"])
        ).round(2)
        df_activos["provision_vacaciones"] = (df_activos["salario_base"] * PORCENTAJES_PRESTACIONALES["vacaciones"]).round(2)
        df_activos["seguridad_social_pension"] = (ibc_base * PORCENTAJES_PRESTACIONALES["pension_empleador"]).round(2)
        df_activos["parafiscales_caja"] = (ibc_base * PORCENTAJES_PRESTACIONALES["caja_compensacion"]).round(2)
        # Parafiscales ICBF (3%) y SENA (2%): aplican a quienes devengan > 10 SMMLV ($17,509,050)
        # (Ordinario > 10 SMMLV sobre el 100%; Salario Integral >= 13 SMMLV sobre el 70% vía ibc_base)
        aplica_parafiscales = es_integral | (df_activos["salario_base"].fillna(0.0) > TOPE_PARAFISCALES_10_SMMLV_2026)
        df_activos["parafiscales_icbf"] = np.where(
            aplica_parafiscales, ibc_base * PORCENTAJES_PRESTACIONALES["icbf"], 0.0
        ).round(2)
        df_activos["parafiscales_sena"] = np.where(
            aplica_parafiscales, ibc_base * PORCENTAJES_PRESTACIONALES["sena"], 0.0
        ).round(2)
        df_activos["seguridad_social_arl"] = (ibc_base * df_activos["tarifa_arl_pct"]).round(2)

        df_activos["total_carga_prestacional"] = (
            df_activos["provision_cesantias"] +
            df_activos["provision_intereses_cesantias"] +
            df_activos["provision_prima"] +
            df_activos["provision_vacaciones"] +
            df_activos["seguridad_social_pension"] +
            df_activos["parafiscales_caja"] +
            df_activos["parafiscales_icbf"] +
            df_activos["parafiscales_sena"] +
            df_activos["seguridad_social_arl"]
        ).round(2)

        df_activos["costo_total_empleador"] = (
            df_activos["total_devengado"] + 
            df_activos["total_carga_prestacional"] + 
            df_activos["administracion_temporal"]
        ).round(2)

        output_gold = self.gold_dir / f"fact_nomina_{year}_{month:02d}.parquet"
        df_activos.to_parquet(output_gold, index=False)
        logger.info(f"Datamart Gold generado: {len(df_activos)} colaboradores activos en {output_gold.name}")

        try:
            from src.database.azure_data_service import azure_data_service
            if azure_data_service.is_connected():
                azure_data_service.save_gold_nomina(df_activos, year, month)
                logger.info(f"Datamart Gold sincronizado en Azure Data Lake: fact_nomina_{year}_{month:02d}.parquet")
        except Exception as e:
            logger.warning(f"No se pudo sincronizar Gold a Azure: {e}")

        return df_activos


if __name__ == "__main__":
    datamart = GoldNominaDatamart()
    df_gold = datamart.generate_monthly_fact(2026, 7)
    from src.exports.report_generator import NominaReportGenerator
    NominaReportGenerator().generate_excel_report(2026, 7)
    print("\n--- RESUMEN DATAMART GOLD CON SÁBANA DE CONCEPTOS (JULIO 2026) ---")
    print(f"Colaboradores Activos  : {len(df_gold)}")
    print(f"Masa Salarial Base     : ${df_gold['salario_base'].sum():,.2f} COP")
    print(f"Comisiones Liquidadas  : ${df_gold['comisiones'].sum():,.2f} COP")
    print(f"Horas Extras Liquidadas: ${df_gold['horas_extras'].sum():,.2f} COP")
    print(f"Total Devengado Real   : ${df_gold['total_devengado'].sum():,.2f} COP")
    print(f"Costo Total Compañía   : ${df_gold['costo_total_empleador'].sum():,.2f} COP")
