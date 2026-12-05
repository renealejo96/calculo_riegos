"""
Motor puro de cálculos agronómicos de riego en milímetros por m² (mm = L/m²)
y utilidades de calendario ISO (soporta años de 52 y 53 semanas como 2026 -> 2653).
100% independiente del sistema operativo (funciona igual en Linux, VPS y Windows).
"""
import datetime

# Parámetros técnicos oficiales de la finca PYGAN
AREA_CAMA_M2: float = 33.0          # m² por cama estándar
DESCARGA_CAMINOS_L: float = 60.0    # litros por pasada por cama estándar (riego caminos / ducha)
AFORO_GOTERO_LH: float = 2.31       # litros/hora por gotero
GOTEROS_POR_CAMA: int = 206         # goteros por cama estándar

# Factores directos de conversión a lámina en mm (L/m²)
CAUDAL_GOTEO_L_MIN_CAMA: float = (AFORO_GOTERO_LH * GOTEROS_POR_CAMA) / 60.0  # 7.931 L/min por cama
FACTOR_CAMINOS_MM_POR_VEZ: float = DESCARGA_CAMINOS_L / AREA_CAMA_M2          # ~1.818182 mm por pasada
FACTOR_GOTEO_MM_POR_MIN: float = CAUDAL_GOTEO_L_MIN_CAMA / AREA_CAMA_M2       # ~0.240333 mm por minuto

DIAS_SEMANA: list[str] = [
    "LUNES",
    "MARTES",
    "MIERCOLES",
    "JUEVES",
    "VIERNES",
    "SABADO",
    "DOMINGO",
]
MAPA_ORDEN_DIA: dict[str, int] = {d: i for i, d in enumerate(DIAS_SEMANA)}


def calcular_riego_caminos_mm(veces: float) -> float:
    """Convierte el número de pasadas de riego de caminos (0, 1, 2, 3...) a mm (L/m²)."""
    return max(0.0, float(veces or 0.0)) * FACTOR_CAMINOS_MM_POR_VEZ


def calcular_riego_goteo_mm(minutos: float) -> float:
    """Convierte los minutos de riego por goteo (0, 7, 10, 15...) a mm (L/m²)."""
    return max(0.0, float(minutos or 0.0)) * FACTOR_GOTEO_MM_POR_MIN


def calcular_registro_diario_mm(
    veces_caminos: float = 0.0,
    min_goteo: float = 0.0,
    precipitacion_mm: float = 0.0,
    evaporacion_mm: float = 0.0,
) -> dict[str, float]:
    """
    Recibe los datos crudos que ingresa el operario / estación y devuelve todas las láminas en mm.
    Esta función será usada directamente por el formulario web de Flask al guardar un riego.
    """
    prec = max(0.0, float(precipitacion_mm or 0.0))
    evap = max(0.0, float(evaporacion_mm or 0.0))
    cam_mm = calcular_riego_caminos_mm(veces_caminos)
    got_mm = calcular_riego_goteo_mm(min_goteo)
    aporte_mm = prec + cam_mm + got_mm
    balance_mm = aporte_mm - evap
    return {
        "veces_caminos": float(veces_caminos or 0.0),
        "min_goteo": float(min_goteo or 0.0),
        "precipitacion_mm": round(prec, 4),
        "riego_caminos_mm": round(cam_mm, 6),
        "riego_goteo_mm": round(got_mm, 6),
        "evaporacion_mm": round(evap, 4),
        "aporte_total_mm": round(aporte_mm, 6),
        "balance_mm": round(balance_mm, 6),
    }


def yyww_actual() -> int:
    """Retorna la semana ISO actual en formato YYWW (ej. 2649 o 2653)."""
    hoy = datetime.date.today()
    iso_y, iso_w, _ = hoy.isocalendar()
    return (iso_y % 100) * 100 + iso_w


def yyww_to_monday(yyww: int) -> datetime.date:
    """Convierte YYWW al lunes ISO correspondiente (soporta años de 52 y 53 semanas)."""
    yy = yyww // 100
    ww = yyww % 100
    year = 2000 + yy
    max_w = datetime.date(year, 12, 28).isocalendar()[1]
    ww = min(max(1, ww), max_w)
    return datetime.date.fromisocalendar(year, ww, 1)


def weeks_between(yyww_start: int, yyww_end: int) -> int:
    """Diferencia exacta en semanas calendario ISO entre dos códigos YYWW."""
    return (yyww_to_monday(yyww_end) - yyww_to_monday(yyww_start)).days // 7


def iter_yyww_range(yyww_start: int, yyww_end: int) -> list[int]:
    """Lista todas las semanas ISO YYWW entre yyww_start y yyww_end inclusive."""
    d = yyww_to_monday(yyww_start)
    d_end = yyww_to_monday(yyww_end)
    out = []
    while d <= d_end:
        iso_y, iso_w, _ = d.isocalendar()
        out.append((iso_y % 100) * 100 + iso_w)
        d += datetime.timedelta(days=7)
    return out
