# -*- coding: utf-8 -*-
"""
Reglas de homologación, tarifas ARL, carga prestacional y clasificación MOD/MOI.
"""

# Tarifas oficiales ARL Colombia según clase de riesgo
TARIFAS_ARL = {
    "minimo": 0.00522,  # 0.522% (Clase I)
    "mínimo": 0.00522,
    "clase 1": 0.00522,
    "clase i": 0.00522,
    "1": 0.00522,
    "bajo": 0.01044,    # 1.044% (Clase II)
    "clase 2": 0.01044,
    "clase ii": 0.01044,
    "2": 0.01044,
    "medio": 0.02436,   # 2.436% (Clase III)
    "clase 3": 0.02436,
    "clase iii": 0.02436,
    "3": 0.02436,
    "alto": 0.04350,    # 4.350% (Clase IV)
    "clase 4": 0.04350,
    "clase iv": 0.04350,
    "4": 0.04350,
    "maximo": 0.06960,  # 6.960% (Clase V)
    "máximo": 0.06960,
    "clase 5": 0.06960,
    "clase v": 0.06960,
    "5": 0.06960
}

# Parámetros Legales Colombia 2026
SMMLV_2026 = 1750905.0
AUXILIO_TRANSPORTE_2026 = 249095.0
TOPE_PARAFISCALES_10_SMMLV_2026 = SMMLV_2026 * 10  # $17,509,050 COP (Art. 114-1 E.T.: > 10 SMMLV paga ICBF y SENA)
SALARIO_MINIMO_INTEGRAL_2026 = SMMLV_2026 * 13     # $22,761,765 COP (Art. 132 CST: 10 SMMLV + 30% factor prestacional)
FACTOR_IBC_INTEGRAL = 0.70                         # 70% base de cotización Seguridad Social y Parafiscales

# Factor de Carga Prestacional y Seguridad Social estándar
PORCENTAJES_PRESTACIONALES = {
    "cesantias": 0.08333,       # 8.33% (0% en Salario Integral)
    "intereses_cesantias": 0.01,# 1.00% mensual (0% en Salario Integral)
    "prima_servicios": 0.08333, # 8.33% (0% en Salario Integral)
    "vacaciones": 0.04167,      # 4.17% (100% del salario en ambos regímenes)
    "salud_empleador": 0.085,   # 8.50% (s/ 70% en Integral)
    "pension_empleador": 0.12,  # 12.00% (s/ 70% en Integral)
    "caja_compensacion": 0.04,  # 4.00% (s/ 70% en Integral)
    "icbf": 0.03,               # 3.00% (> 10 SMMLV s/ 100%; Salario Integral s/ 70%)
    "sena": 0.02,               # 2.00% (> 10 SMMLV s/ 100%; Salario Integral s/ 70%)
}


def es_salario_integral(salario_base: float, rango_salarial: str = "") -> bool:
    """
    Determina si un colaborador tiene Salario Integral (Art. 132 CST):
    - Marcado explícitamente en Buk ('Rango Salarial' contiene 'integral'), o
    - Salario base >= 13 SMMLV 2026 ($22,761,765 COP).
    """
    if rango_salarial and "integral" in str(rango_salarial).lower():
        return True
    try:
        return float(salario_base or 0.0) >= SALARIO_MINIMO_INTEGRAL_2026
    except (TypeError, ValueError):
        return False

def clasificar_mod_moi(cargo: str, area: str = "", centro_costos: str = "") -> str:
    """
    Clasifica a un colaborador como Mano de Obra Directa (MOD) o Indirecta (MOI).
    MOD: Confección, corte, operarios de producción, técnicos de confección, muestras, taller.
    MOI: Administrativos, comercial, marketing, retail, tecnología, gerencia, logística indirecta.
    """
    cargo_clean = (cargo or "").lower()
    area_clean = (area or "").lower()
    cc_clean = (centro_costos or "").upper()

    mod_keywords = [
        "confecci", "costura", "operari", "corte", "patronist", "tallad",
        "estampad", "muestra", "trazo", "maquinista", "filetead", "plancha",
        "rematad", "revisad", "taller", "producci", "loteo", "fusionad",
        "prototipo"
    ]
    
    if any(k in cargo_clean for k in mod_keywords) or any(k in area_clean for k in ["planta", "taller", "corte", "confeccion", "produccion"]):
        return "Mano de Obra Directa (MOD)"
    return "Mano de Obra Indirecta (MOI)"
