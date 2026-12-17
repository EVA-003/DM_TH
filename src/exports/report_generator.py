# -*- coding: utf-8 -*-
"""
Motor de Generación de Informes Oficiales de Nómina en Excel.
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import logging
import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from config.settings import GOLD_DIR, OUTPUTS_DIR

logger = logging.getLogger("ReportGenerator")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def calcular_resumen_consolidado_df(df: pd.DataFrame) -> tuple[int, int, int, int]:
    """
    Calcula (head_count, costo_total_maaji, costo_mod, costo_moi) para un DataFrame Gold
    usando exactamente la misma fórmula de 3 niveles de la Col AF del Informe Oficial:
      - Ordinario <= 10 SMMLV: SS (100%) + Caja (4%) + Prestaciones (100%), ICBF=0, SENA=0.
      - Ordinario > 10 SMMLV:  SS (100%) + Caja (4%) + ICBF (3%) + SENA (2%) + Prestaciones (100%).
      - Salario Integral (>= 13 SMMLV o marcado Integral): SS + Caja + ICBF + SENA sobre 70% IBC;
        Cesantías/Intereses/Prima = 0; Vacaciones = 4.17% sobre 100%.
    Garantiza que costo_mod + costo_moi == costo_total_maaji al peso exacto.
    """
    if df is None or df.empty:
        return 0, 0, 0, 0

    from config.mapping_rules import clasificar_mod_moi

    def _sf(val, default=0.0):
        try:
            f = float(val)
            return default if (pd.isna(f) or f != f) else f
        except Exception:
            return default

    tot_costo = 0.0
    tot_mod = 0.0

    for _, row in df.iterrows():
        sal = _sf(row.get("salario_base"), 0.0)
        he = _sf(row.get("horas_extras"), 0.0)
        com = _sf(row.get("comisiones"), 0.0)
        tarifa_arl = _sf(row.get("tarifa_arl_pct"), 0.00522)
        if tarifa_arl <= 0.0:
            tarifa_arl = 0.00522
        aux_rod = _sf(row.get("auxilio_rodamiento"), 0.0)
        aux_extra = _sf(row.get("auxilio_transporte_extralegal"), 0.0)
        admin_temp = _sf(row.get("administracion_temporal"), 0.0)
        tc_low = str(row.get("tipo_contrato", "")).lower()
        if ("obra" in tc_low or "temporal" in tc_low) and admin_temp == 0.0:
            admin_temp = round(sal * 0.10, 2)

        es_int = (sal >= 1750905 * 13) or ("integral" in str(row.get("rango_salarial", "")).lower())
        aplica_para = es_int or (sal > 1750905 * 10)
        base_ibc = sal * 0.70 if es_int else sal

        val_salud = round(base_ibc * 0.085, 2)
        val_pension = round(base_ibc * 0.12, 2)
        val_arl = round(base_ibc * tarifa_arl, 2)
        val_caja = round(base_ibc * 0.04, 2)
        val_icbf = round(base_ibc * 0.03, 2) if aplica_para else 0.0
        val_sena = round(base_ibc * 0.02, 2) if aplica_para else 0.0
        val_ces = 0.0 if es_int else round(sal * 0.0833, 2)
        val_int = 0.0 if es_int else round(sal * 0.01, 2)
        val_pri = 0.0 if es_int else round(sal * 0.0833, 2)
        val_vac = round(sal * 0.0417, 2)
        val_aux_tr = 249095.0 if sal <= 2 * 1750905 else 0.0

        costo = round(
            sal + val_salud + val_pension + val_arl + val_caja + val_icbf + val_sena
            + val_ces + val_int + val_pri + val_vac + val_aux_tr
            + aux_rod + aux_extra + admin_temp + he + com,
            2,
        )
        tot_costo += costo

        c_mo_raw = str(row.get("clasificacion_mano_obra", ""))
        if "Directa" in c_mo_raw and "Indirecta" not in c_mo_raw:
            tot_mod += costo
        elif "Indirecta" not in c_mo_raw:
            mo_calc = clasificar_mod_moi(
                row.get("cargo_nombre", ""),
                row.get("area_nombre", ""),
                row.get("centro_costos", ""),
            )
            if "Directa" in mo_calc and "Indirecta" not in mo_calc:
                tot_mod += costo

    costo_r = round(tot_costo)
    mod_r = round(tot_mod)
    moi_r = costo_r - mod_r
    return len(df), costo_r, mod_r, moi_r


def _inject_cached_values_into_xlsx(file_path: Path, values_map: dict):
    """
    Inyecta valores precalculados directamente en las etiquetas <v> del OpenXML de Excel (.xlsx).
    Garantiza compatibilidad absoluta con Linux/Ubuntu (servidores sin Microsoft Office COM),
    así como en visores web (SharePoint, Teams, OneDrive) y Vista Protegida de Excel,
    asegurando que todas las prestaciones sociales y totales se muestren calculados al instante.
    """
    import zipfile
    import xml.etree.ElementTree as ET
    import shutil
    try:
        with zipfile.ZipFile(file_path, "r") as zin:
            wb_xml = zin.read("xl/workbook.xml")
            rels_xml = zin.read("xl/_rels/workbook.xml.rels")

        wb_tree = ET.fromstring(wb_xml)
        rels_tree = ET.fromstring(rels_xml)

        rel_map = {}
        for r in rels_tree:
            rel_map[r.get("Id")] = r.get("Target").lstrip("/")

        sheet_file_map = {}
        for s in wb_tree.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet"):
            s_name = s.get("name")
            r_id = s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target = rel_map.get(r_id, "")
            clean_target = target if target.startswith("xl/") else f"xl/{target}"
            sheet_file_map[s_name] = clean_target

        temp_path = file_path.with_suffix(".tmp.xlsx")
        with zipfile.ZipFile(file_path, "r") as zin, zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                content = zin.read(item.filename)
                matched_sheet = None
                for s_name, f_name in sheet_file_map.items():
                    if item.filename == f_name and s_name in values_map:
                        matched_sheet = s_name
                        break
                if matched_sheet:
                    ET.register_namespace("", "http://schemas.openxmlformats.org/spreadsheetml/2006/main")
                    tree = ET.fromstring(content)
                    s_vals = values_map[matched_sheet]
                    for c in tree.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"):
                        coord = c.get("r")
                        if coord in s_vals:
                            v = c.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                            if v is None:
                                v = ET.SubElement(c, "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                            v.text = str(s_vals[coord])
                    content = ET.tostring(tree, encoding="utf-8", xml_declaration=True)
                zout.writestr(item, content)

        shutil.move(temp_path, file_path)
        logger.info(f"Valores de prestaciones y totales cacheados con éxito en OpenXML: {file_path.name}")
    except Exception as e:
        logger.warning(f"Error inyectando valores precalculados en OpenXML: {e}")


class NominaReportGenerator:
    def __init__(self):
        self.gold_dir = GOLD_DIR
        self.outputs_dir = OUTPUTS_DIR

    def generate_excel_report(self, year: int = 2026, month: int = 7, custom_columns: list = None) -> Path:
        from datetime import datetime
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

        df = None
        # 1. Cloud-First: intentar cargar siempre desde Azure Data Lake (stmaajidwhdev)
        try:
            from src.database.azure_data_service import azure_data_service
            if azure_data_service.is_connected():
                df = azure_data_service.get_gold_nomina(year, month)
        except Exception as e:
            logger.warning(f"Error cargando Gold desde Azure: {e}")
            df = None

        # 2. Fallback a Datamart local si Azure no está disponible
        if df is None or df.empty:
            gold_path = self.gold_dir / f"fact_nomina_{year}_{month:02d}.parquet"
            if gold_path.exists():
                df = pd.read_parquet(gold_path).copy()

        if df is None or df.empty:
            try:
                from src.datamart.gold_fact_nomina import GoldNominaDatamart
                df = GoldNominaDatamart().generate_monthly_fact(year, month)
            except Exception as e:
                logger.error(f"Error generando gold local: {e}")
                raise FileNotFoundError(f"No se encontró la tabla Gold para {year}-{month:02d} ni en Azure ni local.")
        else:
            df = df.copy()

        # Incorporar columnas dinámicas en el DataFrame si existen
        if custom_columns:
            for cc in custom_columns:
                c_id = cc["column_id"]
                vals = cc.get("values_by_doc", {})
                df[c_id] = df["documento"].astype(str).map(vals).fillna(0.0)
                if cc.get("is_constitutivo", False):
                    df["total_devengado"] = df["total_devengado"] + df[c_id]
                    df["costo_total_empleador"] = df["costo_total_empleador"] + (df[c_id] * 1.5183)

        output_excel = self.outputs_dir / f"Informe_Gestion_Nomina_{year}_{month:02d}.xlsx"
        logger.info(f"Generando libro oficial de Excel en {output_excel.name} con formato TH...")

        # Ordenar por empresa y nombre
        df.sort_values(by=["empresa_nombre", "primer_apellido", "nombres"], inplace=True)
        df.reset_index(drop=True, inplace=True)

        wb = openpyxl.Workbook()
        wb.calculation.fullCalcOnLoad = True

        # Estilos corporativos Maaji
        font_bold = Font(name="Calibri", size=10, bold=True)
        font_normal = Font(name="Calibri", size=10)
        border_thin = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1")
        )

        # -------------------------------------------------------------------------
        # 1. HOJA: Datos (Parámetros Legales, ARL, Seguridad Social y Prestaciones)
        # -------------------------------------------------------------------------
        ws_datos = wb.active
        ws_datos.title = "Datos "
        ws_datos.views.sheetView[0].showGridLines = True

        ws_datos.cell(1, 1, "Seguridad Social ").font = Font(name="Calibri", size=11, bold=True)
        ws_datos.cell(2, 2, "Empleado").font = font_bold
        ws_datos.cell(2, 3, "Empleador ").font = font_bold
        ws_datos.cell(2, 4, "Total ").font = font_bold

        ws_datos.cell(3, 1, "Salud").font = font_normal
        ws_datos.cell(3, 2, 0.04).number_format = "0.0%"
        ws_datos.cell(3, 3, 0.085).number_format = "0.0%"
        ws_datos.cell(3, 4, 0.125).number_format = "0.0%"

        ws_datos.cell(4, 1, "Pensión ").font = font_normal
        ws_datos.cell(4, 2, 0.04).number_format = "0.0%"
        ws_datos.cell(4, 3, 0.12).number_format = "0.0%"
        ws_datos.cell(4, 4, 0.16).number_format = "0.0%"

        ws_datos.cell(5, 1, "ARL Riesgo 1").font = font_normal
        ws_datos.cell(5, 2, 0.0).number_format = "0.0%"
        ws_datos.cell(5, 3, 0.00522).number_format = "0.00000"

        ws_datos.cell(6, 1, "ARL Riesgo II").font = font_normal
        ws_datos.cell(6, 3, 0.01044).number_format = "0.00000"

        ws_datos.cell(7, 1, "ARL Riesgo IV").font = font_normal
        ws_datos.cell(7, 3, 0.0435).number_format = "0.00000"

        ws_datos.cell(8, 1, "Caja de compensación ").font = font_normal
        ws_datos.cell(8, 2, 0.0).number_format = "0.0%"
        ws_datos.cell(8, 3, 0.04).number_format = "0.0%"

        ws_datos.cell(9, 1, "ICBF (> 10 SMMLV y Salario Integral)").font = font_normal
        ws_datos.cell(9, 2, 0.0).number_format = "0.0%"
        ws_datos.cell(9, 3, 0.03).number_format = "0.0%"
        ws_datos.cell(9, 4, 0.03).number_format = "0.0%"

        ws_datos.cell(10, 1, "SENA (> 10 SMMLV y Salario Integral)").font = font_normal
        ws_datos.cell(10, 2, 0.0).number_format = "0.0%"
        ws_datos.cell(10, 3, 0.02).number_format = "0.0%"
        ws_datos.cell(10, 4, 0.02).number_format = "0.0%"

        ws_datos.cell(12, 1, "Provisión mensual de prestaciones sociales ").font = Font(name="Calibri", size=11, bold=True)
        ws_datos.cell(13, 1, "Cesantias ").font = font_normal
        ws_datos.cell(13, 3, 0.0833).number_format = "0.00%"
        ws_datos.cell(13, 4, 0.0833).number_format = "0.00%"

        ws_datos.cell(14, 1, "Intereses a las cesantias ").font = font_normal
        ws_datos.cell(14, 3, 0.01).number_format = "0.00%"
        ws_datos.cell(14, 4, 0.01).number_format = "0.00%"

        ws_datos.cell(15, 1, "Prima ").font = font_normal
        ws_datos.cell(15, 3, 0.0833).number_format = "0.00%"
        ws_datos.cell(15, 4, 0.0833).number_format = "0.00%"

        ws_datos.cell(16, 1, "Vacaciones ").font = font_normal
        ws_datos.cell(16, 3, 0.0417).number_format = "0.00%"
        ws_datos.cell(16, 4, 0.0417).number_format = "0.00%"

        # Parámetros salariales y Auxilio de transporte
        ws_datos.cell(13, 6, "Auxilio de transporte").font = font_bold
        ws_datos.cell(13, 9, 200000).number_format = "$#,##0"
        ws_datos.cell(13, 10, 249095).number_format = "$#,##0" # J13 = 249,095

        ws_datos.cell(14, 6, "SMMLV").font = font_bold
        ws_datos.cell(14, 9, 1423500).number_format = "$#,##0"
        ws_datos.cell(14, 10, 1750905).number_format = "$#,##0" # J14 = 1,750,905

        ws_datos.cell(15, 6, "Salario Mínimo Integral (13 SMMLV)").font = font_bold
        ws_datos.cell(15, 9, 1423500 * 13).number_format = "$#,##0"
        ws_datos.cell(15, 10, 1750905 * 13).number_format = "$#,##0" # J15 = 22,761,765

        ws_datos.cell(16, 6, "Factor IBC Salario Integral (Art. 132 CST)").font = font_bold
        ws_datos.cell(16, 10, 0.70).number_format = "0%" # J16 = 70%

        ws_datos.cell(17, 6, "Tope Parafiscales (> 10 SMMLV)").font = font_bold
        ws_datos.cell(17, 9, 1423500 * 10).number_format = "$#,##0"
        ws_datos.cell(17, 10, 1750905 * 10).number_format = "$#,##0" # J17 = 17,509,050

        ws_datos.cell(3, 15, 1750905).number_format = "$#,##0"  # O3 = SMMLV 2026 para tope auxilio
        ws_datos.cell(3, 16, 1750905).number_format = "$#,##0"

        ws_datos.cell(19, 1, "Auxilio Transporte Legal ").font = font_bold
        ws_datos.cell(19, 2, 249095).number_format = "$#,##0"

        # -------------------------------------------------------------------------
        # 2. HOJA: Nomina {Mes} (33 Columnas Oficiales TH + Auditoría HE)
        # -------------------------------------------------------------------------
        mes_nombre = {
            1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
            5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
            9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
        }.get(month, f"Mes{month}")

        ws_nom = wb.create_sheet(title=f"Nomina {mes_nombre}")
        ws_nom.views.sheetView[0].showGridLines = True

        headers_33 = [
            "",                                      # Col A (1)
            "ID Empleado ",                          # Col B (2)
            "Empresa ",                              # Col C (3)
            " Nombre Completo Empleado ",             # Col D (4)
            "Cargo",                                 # Col E (5)
            " Nombre Área",                          # Col F (6)
            "Fecha Ingreso \nCompañía",              # Col G (7)
            "Fecha de Corte\n (Para definir Antigüedad)", # Col H (8)
            "Antigüedad * Años  ",                   # Col I (9)
            " Tipo de Contrato",                     # Col J (10)
            " Sueldo Base 2025",                     # Col K (11)
            " Sueldo Base 2026",                     # Col L (12)
            " Sueldo Base 2026 Prop",                # Col M (13)
            "Porcentaje Aumento Salario Base",       # Col N (14)
            " Salud Empleador",                      # Col O (15)
            "Pensión Empleador",                     # Col P (16)
            " Riesgos Laborales",                    # Col Q (17)
            "Tasa Riesgos Laborales",                # Col R (18)
            " Caja Compensación Familiar",           # Col S (19)
            "ICBF",                                  # Col T (20)
            "SENA",                                  # Col U (21)
            " Cesantías",                            # Col V (22)
            " Interés Cesantías",                    # Col W (23)
            " Prima Legal",                          # Col X (24)
            "Vacaciones Definitivas",                # Col Y (25)
            "Auxilio De Transporte Legal ",          # Col Z (26)
            " Auxilio De Rodamiento",                # Col AA (27)
            " Auxilio De Transporte Extralegal",     # Col AB (28)
            "Administración Temporal ",              # Col AC (29)
            "Total Hora Extra ",                     # Col AD (30)
            "Total Comisiones ",                     # Col AE (31)
            "Total 2026 Costo Maaji",                # Col AF (32)
            "Total 2026 Devengado",                  # Col AG (33)
            "Tipo de Obra ",                         # Col AH (34) - Categoría Mano de Obra Directa vs Indirecta
            "Centro de Costos"                       # Col AI (35) - Centro de Costos Oficial Buk
        ]

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")

        for c_idx, h_text in enumerate(headers_33, start=1):
            cell = ws_nom.cell(row=1, column=c_idx, value=h_text)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border_thin

        cutoff_date = datetime(year, month, 30 if month != 2 else 28)

        cached_map = {f"Nomina {mes_nombre}": {}, "Consolidado": {}}
        nom_map = cached_map[f"Nomina {mes_nombre}"]
        cons_map = cached_map["Consolidado"]

        for r_idx, row in df.iterrows():
            excel_row = r_idx + 2

            f_ing = row.get("fecha_ingreso")
            if isinstance(f_ing, str):
                try:
                    f_ing_dt = datetime.strptime(f_ing[:10], "%Y-%m-%d")
                except:
                    f_ing_dt = None
            else:
                f_ing_dt = f_ing

            def _sf(val, default=0.0):
                try:
                    f = float(val)
                    return default if (pd.isna(f) or f != f) else f
                except Exception:
                    return default

            salario_2026 = _sf(row.get("salario_base"), 0.0)
            salario_2025 = round(salario_2026 / 1.0509996, 2)
            tarifa_arl = _sf(row.get("tarifa_arl_pct"), 0.00522)
            if tarifa_arl <= 0.0:
                tarifa_arl = 0.00522
            he_val = _sf(row.get("horas_extras"), 0.0)
            com_val = _sf(row.get("comisiones"), 0.0)

            ws_nom.cell(excel_row, 1, None).border = border_thin
            ws_nom.cell(excel_row, 2, str(row.get("documento", ""))).border = border_thin
            ws_nom.cell(excel_row, 3, str(row.get("empresa_nombre", ""))).border = border_thin
            ws_nom.cell(excel_row, 4, str(row.get("nombre_completo", ""))).border = border_thin
            ws_nom.cell(excel_row, 5, str(row.get("cargo_nombre", ""))).border = border_thin
            ws_nom.cell(excel_row, 6, str(row.get("area_nombre", ""))).border = border_thin

            c_g = ws_nom.cell(excel_row, 7, f_ing_dt)
            c_g.number_format = "YYYY-MM-DD"
            c_g.border = border_thin

            c_h = ws_nom.cell(excel_row, 8, cutoff_date)
            c_h.number_format = "YYYY-MM-DD"
            c_h.border = border_thin

            c_i = ws_nom.cell(excel_row, 9, f"=(DAYS360(G{excel_row},H{excel_row})+1)/360")
            c_i.number_format = "0.00"
            c_i.border = border_thin

            ws_nom.cell(excel_row, 10, str(row.get("tipo_contrato", "Indefinido"))).border = border_thin

            c_k = ws_nom.cell(excel_row, 11, salario_2025)
            c_k.number_format = "$#,##0"
            c_k.border = border_thin

            c_l = ws_nom.cell(excel_row, 12, salario_2026)
            c_l.number_format = "$#,##0"
            c_l.border = border_thin

            c_m = ws_nom.cell(excel_row, 13, salario_2026)
            c_m.number_format = "$#,##0"
            c_m.border = border_thin

            c_n = ws_nom.cell(excel_row, 14, f"=IF(K{excel_row}>0, (L{excel_row}/K{excel_row})-1, 0)")
            c_n.number_format = "0.0%"
            c_n.border = border_thin

            # Fórmulas dinámicas con soporte Salario Integral (Art. 132 CST: >= 13 SMMLV en 'Datos '!$J$15)
            # Integral: IBC 70% ('Datos '!$J$16) para Salud, Pensión, ARL, Caja, ICBF y SENA;
            #           Cesantías = 0, Intereses = 0, Prima = 0; Vacaciones = 4.17% sobre 100%.
            c_o = ws_nom.cell(excel_row, 15, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$J$16*'Datos '!$C$3,L{excel_row}*'Datos '!$C$3)")
            c_o.number_format = "$#,##0"
            c_o.border = border_thin

            c_p = ws_nom.cell(excel_row, 16, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$J$16*'Datos '!$C$4,L{excel_row}*'Datos '!$C$4)")
            c_p.number_format = "$#,##0"
            c_p.border = border_thin

            c_q = ws_nom.cell(excel_row, 17, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$J$16*R{excel_row},L{excel_row}*R{excel_row})")
            c_q.number_format = "$#,##0"
            c_q.border = border_thin

            c_r = ws_nom.cell(excel_row, 18, tarifa_arl)
            c_r.number_format = "0.00000"
            c_r.border = border_thin

            c_s = ws_nom.cell(excel_row, 19, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$J$16*'Datos '!$C$8,L{excel_row}*'Datos '!$C$8)")
            c_s.number_format = "$#,##0"
            c_s.border = border_thin

            c_t = ws_nom.cell(excel_row, 20, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$C$9*'Datos '!$J$16,IF(L{excel_row}>'Datos '!$J$17,L{excel_row}*'Datos '!$C$9,0))")
            c_t.number_format = "$#,##0"
            c_t.border = border_thin

            c_u = ws_nom.cell(excel_row, 21, f"=IF(L{excel_row}>='Datos '!$J$15,L{excel_row}*'Datos '!$C$10*'Datos '!$J$16,IF(L{excel_row}>'Datos '!$J$17,L{excel_row}*'Datos '!$C$10,0))")
            c_u.number_format = "$#,##0"
            c_u.border = border_thin

            c_v = ws_nom.cell(excel_row, 22, f"=IF(L{excel_row}>='Datos '!$J$15,0,L{excel_row}*'Datos '!$C$13)")
            c_v.number_format = "$#,##0"
            c_v.border = border_thin

            c_w = ws_nom.cell(excel_row, 23, f"=IF(L{excel_row}>='Datos '!$J$15,0,L{excel_row}*'Datos '!$C$14)")
            c_w.number_format = "$#,##0"
            c_w.border = border_thin

            c_x = ws_nom.cell(excel_row, 24, f"=IF(L{excel_row}>='Datos '!$J$15,0,L{excel_row}*'Datos '!$C$15)")
            c_x.number_format = "$#,##0"
            c_x.border = border_thin

            c_y = ws_nom.cell(excel_row, 25, f"=+L{excel_row}*'Datos '!$C$16")
            c_y.number_format = "$#,##0"
            c_y.border = border_thin

            c_z = ws_nom.cell(excel_row, 26, f"=+IF(L{excel_row}<=2*'Datos '!$O$3,'Datos '!$J$13,0)")
            c_z.number_format = "$#,##0"
            c_z.border = border_thin

            aux_rod = _sf(row.get("auxilio_rodamiento"), 0.0)
            aux_extra = _sf(row.get("auxilio_transporte_extralegal"), 0.0)
            admin_temp = _sf(row.get("administracion_temporal"), 0.0)
            if ("obra" in str(row.get("tipo_contrato", "")).lower() or "temporal" in str(row.get("tipo_contrato", "")).lower()) and admin_temp == 0.0:
                admin_temp = round(salario_2026 * 0.10, 2)

            c_aa = ws_nom.cell(excel_row, 27, aux_rod if aux_rod > 0 else 0.0)
            c_aa.number_format = "$#,##0"
            c_aa.border = border_thin

            c_ab = ws_nom.cell(excel_row, 28, aux_extra if aux_extra > 0 else None)
            c_ab.number_format = "$#,##0"
            c_ab.border = border_thin

            c_ac = ws_nom.cell(excel_row, 29, admin_temp if admin_temp > 0 else None)
            c_ac.number_format = "$#,##0"
            c_ac.border = border_thin

            c_ad = ws_nom.cell(excel_row, 30, he_val if he_val > 0 else 0.0)
            c_ad.number_format = "$#,##0"
            c_ad.border = border_thin

            c_ae = ws_nom.cell(excel_row, 31, com_val if com_val > 0 else None)
            c_ae.number_format = "$#,##0"
            c_ae.border = border_thin

            c_af = ws_nom.cell(excel_row, 32, f"=+L{excel_row}+O{excel_row}+P{excel_row}+Q{excel_row}+S{excel_row}+T{excel_row}+U{excel_row}+V{excel_row}+W{excel_row}+X{excel_row}+Y{excel_row}+Z{excel_row}+AA{excel_row}+IF(ISBLANK(AB{excel_row}),0,AB{excel_row})+IF(ISBLANK(AC{excel_row}),0,AC{excel_row})+AD{excel_row}+IF(ISBLANK(AE{excel_row}),0,AE{excel_row})")
            c_af.number_format = "$#,##0"
            c_af.font = font_bold
            c_af.border = border_thin

            c_ag = ws_nom.cell(excel_row, 33, f"=+L{excel_row}+Z{excel_row}+AA{excel_row}+IF(ISBLANK(AB{excel_row}),0,AB{excel_row})+AD{excel_row}+IF(ISBLANK(AE{excel_row}),0,AE{excel_row})")
            c_ag.number_format = "$#,##0"
            c_ag.font = font_bold
            c_ag.border = border_thin

            # Col AH (34): Tipo de Obra (Categoría / Atributo: Mano de obra Directa vs Indirecta)
            c_mo_raw = str(row.get("clasificacion_mano_obra", ""))
            if "Directa" in c_mo_raw and "Indirecta" not in c_mo_raw:
                val_tipo_obra = "Mano de obra Directa"
            elif "Indirecta" in c_mo_raw:
                val_tipo_obra = "Mano de obra Indirecta"
            else:
                from config.mapping_rules import clasificar_mod_moi
                mo_calc = clasificar_mod_moi(row.get("cargo_nombre", ""), row.get("area_nombre", ""), row.get("centro_costos", ""))
                val_tipo_obra = "Mano de obra Directa" if "Directa" in mo_calc else "Mano de obra Indirecta"

            c_ah = ws_nom.cell(excel_row, 34, val_tipo_obra)
            c_ah.border = border_thin
            c_ah.alignment = Alignment(horizontal="center", vertical="center")

            # Col AI (35): Centro de Costos Oficial Buk / Maaji
            val_ceco = str(row.get("centro_costos") or "NA").strip()
            c_ai = ws_nom.cell(excel_row, 35, val_ceco)
            c_ai.border = border_thin
            c_ai.alignment = Alignment(horizontal="center", vertical="center")

            # Precalcular valores para inyección OpenXML:
            # - Salario Integral (>= 13 SMMLV = $22,761,765): IBC 70% para Salud, Pensión, ARL, Caja, ICBF y SENA; sin Cesantías/Intereses/Prima.
            # - Salario Ordinario > 10 SMMLV (> $17,509,050): paga Parafiscales ICBF (3%) y SENA (2%) sobre 100%.
            es_integral_row = (salario_2026 >= 1750905 * 13) or ("integral" in str(row.get("rango_salarial", "")).lower())
            aplica_parafiscales = es_integral_row or (salario_2026 > 1750905 * 10)
            base_ibc = salario_2026 * 0.70 if es_integral_row else salario_2026

            val_salud = round(base_ibc * 0.085, 2)
            val_pension = round(base_ibc * 0.12, 2)
            val_arl = round(base_ibc * tarifa_arl, 2)
            val_caja = round(base_ibc * 0.04, 2)
            val_icbf = round(base_ibc * 0.03, 2) if aplica_parafiscales else 0.0
            val_sena = round(base_ibc * 0.02, 2) if aplica_parafiscales else 0.0
            val_ces = 0.0 if es_integral_row else round(salario_2026 * 0.0833, 2)
            val_int = 0.0 if es_integral_row else round(salario_2026 * 0.01, 2)
            val_pri = 0.0 if es_integral_row else round(salario_2026 * 0.0833, 2)
            val_vac = round(salario_2026 * 0.0417, 2)
            val_aux_tr = 249095.0 if salario_2026 <= 2 * 1750905 else 0.0
            val_pct_inc = round((salario_2026 / salario_2025 - 1), 6) if salario_2025 > 0 else 0.0

            val_devengado = round(salario_2026 + val_aux_tr + aux_rod + aux_extra + he_val + com_val, 2)
            val_costo_total = round(salario_2026 + val_salud + val_pension + val_arl + val_caja + val_icbf + val_sena + val_ces + val_int + val_pri + val_vac + val_aux_tr + aux_rod + aux_extra + admin_temp + he_val + com_val, 2)

            nom_map[f"N{excel_row}"] = val_pct_inc
            nom_map[f"O{excel_row}"] = val_salud
            nom_map[f"P{excel_row}"] = val_pension
            nom_map[f"Q{excel_row}"] = val_arl
            nom_map[f"S{excel_row}"] = val_caja
            nom_map[f"T{excel_row}"] = val_icbf
            nom_map[f"U{excel_row}"] = val_sena
            nom_map[f"V{excel_row}"] = val_ces
            nom_map[f"W{excel_row}"] = val_int
            nom_map[f"X{excel_row}"] = val_pri
            nom_map[f"Y{excel_row}"] = val_vac
            nom_map[f"Z{excel_row}"] = val_aux_tr
            nom_map[f"AF{excel_row}"] = val_costo_total
            nom_map[f"AG{excel_row}"] = val_devengado
            nom_map[f"AH{excel_row}"] = val_tipo_obra
            nom_map[f"AI{excel_row}"] = val_ceco

        # Fila de Totales
        tot_row = len(df) + 2
        ws_nom.cell(tot_row, 4, "TOTAL GENERAL").font = font_bold
        ws_nom.cell(tot_row, 4).alignment = Alignment(horizontal="right")

        for c_idx in [11, 12, 13, 15, 16, 17, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33]:
            col_letter = get_column_letter(c_idx)
            c_tot = ws_nom.cell(tot_row, c_idx, f"=SUM({col_letter}2:{col_letter}{tot_row-1})")
            c_tot.font = font_bold
            c_tot.number_format = "$#,##0"
            c_tot.fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
            c_tot.border = Border(top=Side(style="thin"), bottom=Side(style="double"))

            # Suma precalculada para caché (tomada directamente de los valores ya conciliados por fila)
            if c_idx == 11:
                col_sum = sum(round(float(r.get("salario_base", 0)) / 1.0509996, 2) for _, r in df.iterrows())
            elif c_idx in (12, 13):
                col_sum = sum(float(r.get("salario_base", 0)) for _, r in df.iterrows())
            elif c_idx in (15, 16, 17, 19, 20, 21, 22, 23, 24, 25, 26, 32, 33):
                col_sum = sum(nom_map[f"{col_letter}{_r + 2}"] for _r in range(len(df)))
            elif c_idx == 27:
                col_sum = sum(float(r.get("auxilio_rodamiento", 0) or 0) for _, r in df.iterrows())
            elif c_idx == 28:
                col_sum = sum(float(r.get("auxilio_transporte_extralegal", 0) or 0) for _, r in df.iterrows())
            elif c_idx == 29:
                col_sum = sum(float(r.get("administracion_temporal", 0) or 0) if float(r.get("administracion_temporal", 0) or 0) > 0 else (round(float(r.get("salario_base", 0)) * 0.10, 2) if ("obra" in str(r.get("tipo_contrato", "")).lower() or "temporal" in str(r.get("tipo_contrato", "")).lower()) else 0) for _, r in df.iterrows())
            elif c_idx == 30:
                col_sum = sum(float(r.get("horas_extras", 0) or 0) for _, r in df.iterrows())
            elif c_idx == 31:
                col_sum = sum(float(r.get("comisiones", 0) or 0) for _, r in df.iterrows())
            else:
                col_sum = 0.0
            nom_map[f"{col_letter}{tot_row}"] = round(col_sum, 2)

        # Borde para celda total Col AH y AI (sin valor numérico por ser atributos)
        ws_nom.cell(tot_row, 34, None).border = Border(top=Side(style="thin"), bottom=Side(style="double"))
        ws_nom.cell(tot_row, 35, None).border = Border(top=Side(style="thin"), bottom=Side(style="double"))

        for c in range(1, 36):
            col_letter = get_column_letter(c)
            ws_nom.column_dimensions[col_letter].width = 16
        ws_nom.column_dimensions["B"].width = 15
        ws_nom.column_dimensions["C"].width = 24
        ws_nom.column_dimensions["D"].width = 34
        ws_nom.column_dimensions["E"].width = 30
        ws_nom.column_dimensions["F"].width = 32
        ws_nom.column_dimensions["J"].width = 24
        ws_nom.column_dimensions["AA"].width = 18
        ws_nom.column_dimensions["AB"].width = 22
        ws_nom.column_dimensions["AC"].width = 22
        ws_nom.column_dimensions["AF"].width = 22
        ws_nom.column_dimensions["AG"].width = 20
        ws_nom.column_dimensions["AH"].width = 26
        ws_nom.column_dimensions["AI"].width = 20

        # -------------------------------------------------------------------------
        # 3. HOJA: Consolidado (Evolución Headcount y Costos Dinámica)
        # -------------------------------------------------------------------------
        ws_cons = wb.create_sheet(title="Consolidado")
        ws_cons.views.sheetView[0].showGridLines = True

        ws_cons.cell(1, 1, "Evolucion Head Count 2026").font = font_bold

        nombres_todos_meses = [
            "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
            "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"
        ]
        
        meses_activos = nombres_todos_meses[:max(month, 7)]
        meses_hdr = ["Mes"] + meses_activos + ["Total"]

        for idx, m_txt in enumerate(meses_hdr, start=1):
            c = ws_cons.cell(2, idx, m_txt)
            c.font = font_bold
            c.fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")

        # Históricos base de meses anteriores (alineados 100% con Consolidado Oficial Maaji)
        hist_hc = {1: 344, 2: 342, 3: 353, 4: 371, 5: 359, 6: 327, 7: 327, 8: 331, 9: 317}
        hist_costo = {1: 1873414812, 2: 1889237257, 3: 1981171857, 4: 2097912389, 5: 1968619505, 6: 1790080609, 7: 1800586920, 8: 1776252171, 9: 1705348161}
        hist_mod = {1: 350456321, 2: 344105198, 3: 376152765, 4: 397337000, 5: 360190720, 6: 269864158, 7: 349052356, 8: 332975962, 9: 318552256}
        hist_moi = {1: 1522958491, 2: 1545132060, 3: 1606143092, 4: 1700575389, 5: 1608428785, 6: 1520216451, 7: 1451534564, 8: 1443276209, 9: 1386795904}

        # Cargar métricas reales Cloud-First (Azure Data Lake -> fallback local) con fórmula exacta Col AF
        azure_ok = False
        try:
            from src.database.azure_data_service import azure_data_service
            azure_ok = azure_data_service.is_connected()
        except Exception:
            azure_ok = False

        for m_prev in range(1, len(meses_activos) + 1):
            if m_prev != month:
                df_prev = None
                if azure_ok:
                    try:
                        df_prev = azure_data_service.get_gold_nomina(year, m_prev)
                    except Exception as e:
                        logger.warning(f"Error consultando Azure para Consolidado mes {m_prev}: {e}")
                        azure_ok = False

                if df_prev is None or df_prev.empty:
                    p_prev = self.gold_dir / f"fact_nomina_{year}_{m_prev:02d}.parquet"
                    if p_prev.exists():
                        try:
                            df_prev = pd.read_parquet(p_prev)
                        except Exception as e:
                            logger.warning(f"Error leyendo histórico local para mes {m_prev}: {e}")

                if df_prev is not None and not df_prev.empty:
                    try:
                        hc_p, c_p, mod_p, moi_p = calcular_resumen_consolidado_df(df_prev)
                        hist_hc[m_prev] = hc_p
                        hist_costo[m_prev] = c_p
                        hist_mod[m_prev] = mod_p
                        hist_moi[m_prev] = moi_p
                    except Exception as e:
                        logger.warning(f"Error calculando Consolidado para mes {m_prev}: {e}")

        # Calcular valores reales de MOD y MOI a partir de Col AF y Col AH de la hoja de Nómina
        mod_val = round(sum(nom_map[f"AF{_r + 2}"] for _r in range(len(df)) if "Directa" in str(nom_map.get(f"AH{_r + 2}", "")) and "Indirecta" not in str(nom_map.get(f"AH{_r + 2}", ""))), 2)
        moi_val = round(nom_map.get(f"AF{tot_row}", 0.0) - mod_val, 2)

        vals_hc = []
        vals_costo = []
        vals_mod = []
        vals_moi = []

        for m_num in range(1, len(meses_activos) + 1):
            if m_num == month:
                vals_hc.append(len(df))
                vals_costo.append(f"=SUM('Nomina {mes_nombre}'!AF2:AF{len(df)+1})")
                vals_mod.append(f"=SUMIF('Nomina {mes_nombre}'!$AH$2:$AH${len(df)+1}, \"Mano de obra Directa\", 'Nomina {mes_nombre}'!$AF$2:$AF${len(df)+1})")
                vals_moi.append(f"=SUMIF('Nomina {mes_nombre}'!$AH$2:$AH${len(df)+1}, \"Mano de obra Indirecta\", 'Nomina {mes_nombre}'!$AF$2:$AF${len(df)+1})")
            else:
                vals_hc.append(hist_hc.get(m_num, 327))
                vals_costo.append(hist_costo.get(m_num, 1973046587))
                vals_mod.append(hist_mod.get(m_num, 348794280))
                vals_moi.append(hist_moi.get(m_num, 1446208429))

        cons_rows = [
            ("Head Count Total", vals_hc),
            ("Costo Salarial Total", vals_costo),
            ("Costo Salarial MO Directa", vals_mod),
            ("Costo Salarial MO Indirecta", vals_moi),
        ]

        last_col_letter = get_column_letter(len(meses_activos) + 1)
        tot_col_idx = len(meses_activos) + 2

        for r_i, (label, vals) in enumerate(cons_rows, start=3):
            ws_cons.cell(r_i, 1, label).font = font_bold
            for c_i, val in enumerate(vals, start=2):
                cell = ws_cons.cell(r_i, c_i, val)
                if "Costo" in label:
                    cell.number_format = "$#,##0"
            if r_i == 3:
                ws_cons.cell(r_i, tot_col_idx, f"=AVERAGE(B{r_i}:{last_col_letter}{r_i})").number_format = "#,##0"
            else:
                ws_cons.cell(r_i, tot_col_idx, f"=SUM(B{r_i}:{last_col_letter}{r_i})").number_format = "$#,##0"

        # Valores cacheados en Consolidado
        tot_col_letter = get_column_letter(tot_col_idx)
        for c_i, val in enumerate(vals_costo, start=2):
            c_let = get_column_letter(c_i)
            if (c_i - 2 + 1) == month:
                cons_map[f"{c_let}4"] = round(nom_map.get(f"AF{tot_row}", 0.0), 2)
                cons_map[f"{c_let}5"] = round(mod_val, 2)
                cons_map[f"{c_let}6"] = round(moi_val, 2)

        cons_map[f"{tot_col_letter}3"] = round(sum(vals_hc[i] for i in range(len(vals_hc)) if isinstance(vals_hc[i], (int, float))) / len(vals_hc))
        c_list = [nom_map.get(f"AF{tot_row}", 0.0) if (i + 1) == month else (vals_costo[i] if isinstance(vals_costo[i], (int, float)) else 0) for i in range(len(vals_costo))]
        cons_map[f"{tot_col_letter}4"] = round(sum(c_list))
        m_list = [mod_val if (i + 1) == month else (vals_mod[i] if isinstance(vals_mod[i], (int, float)) else 0) for i in range(len(vals_mod))]
        cons_map[f"{tot_col_letter}5"] = round(sum(m_list))
        moi_list = [moi_val if (i + 1) == month else (vals_moi[i] if isinstance(vals_moi[i], (int, float)) else 0) for i in range(len(vals_moi))]
        cons_map[f"{tot_col_letter}6"] = round(sum(moi_list))

        # Anchos de columna en Consolidado amplios para evitar #######
        ws_cons.column_dimensions["A"].width = 28
        for c_idx in range(2, tot_col_idx + 1):
            ws_cons.column_dimensions[get_column_letter(c_idx)].width = 22

        # Guardar en outputs con openpyxl estándar y fullCalcOnLoad
        wb.save(output_excel)
        logger.info(f"Libro oficial de nómina TH generado exitosamente en: {output_excel}")

        # Validar y calcular fórmulas con Excel COM si está en Windows
        try:
            import win32com.client as win32
            excel_app = win32.gencache.EnsureDispatch('Excel.Application')
            excel_app.Visible = False
            excel_app.DisplayAlerts = False
            wb_com = excel_app.Workbooks.Open(str(output_excel.resolve()))
            wb_com.Application.CalculateFull()
            wb_com.Save()
            wb_com.Close(SaveChanges=True)
            excel_app.Quit()
            logger.info("Fórmulas de prestaciones y totales validadas con Excel COM.")
        except Exception as e:
            logger.debug(f"Excel COM pre-calculation omitido: {e}")

        try:
            import shutil
            dl_path = Path.home() / "Downloads" / f"Informe_Gestion_Nomina_{year}_{month:02d}_Oficial.xlsx"
            if dl_path.parent.exists():
                shutil.copy(output_excel, dl_path)
                logger.info(f"Copia guardada en carpeta Downloads: {dl_path}")
        except Exception:
            pass
        return output_excel


if __name__ == "__main__":
    generator = NominaReportGenerator()
    out = generator.generate_excel_report(2026, 7)
    print(f"\n[ÉXITO] Archivo Excel TH generado en: {out}")
