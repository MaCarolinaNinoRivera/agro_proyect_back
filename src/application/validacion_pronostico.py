from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from src.domain.clima_entities import GRADIENTE_C_POR_M

VARIANTES_MODELO = ("gfs_crudo", "gfs_altitud", "gfs_altitud_sesgo")
REFERENCIAS = ("persistencia", "climatologia")
VARIANTES = VARIANTES_MODELO + REFERENCIAS
EVENTOS = {"riesgo_3c": 3.0, "riesgo_alto_1c": 1.0, "helada_0c": 0.0}
UMBRALES_ALERTA = [round(-2 + 0.5 * i, 1) for i in range(21)]     # −2 … 8 °C
MINIMO_PARES_SESGO = 30
ALTITUD_MAXIMA_AGRICOLA_M = 3600

@dataclass(frozen=True)
class Par:
    codigo_estacion: str
    fecha: date
    anticipacion_h: int
    tmin_celda: float
    altitud_celda: float
    altitud_estacion: float
    observada: float

    @property
    def dias(self) -> int:
        """0: la noche que viene (menos de 24 h) · 1: la siguiente · 2: la de después."""
        return self.anticipacion_h // 24

def a_estacion(p: Par) -> float:
    return p.tmin_celda + GRADIENTE_C_POR_M * (p.altitud_estacion - p.altitud_celda)

def _sesgos_fuera_del_mes(pares: List[Par]) -> Dict[Par, float]:
    """Error promedio de cada estación y anticipación, sin usar el mismo mes (no hay trampa)."""
    total: Dict[Tuple, List[float]] = defaultdict(lambda: [0.0, 0])
    por_mes: Dict[Tuple, List[float]] = defaultdict(lambda: [0.0, 0])
    for p in pares:
        error = a_estacion(p) - p.observada
        for tabla, clave in ((total, (p.codigo_estacion, p.dias)),
                             (por_mes, (p.codigo_estacion, p.dias, p.fecha.year, p.fecha.month))):
            tabla[clave][0] += error
            tabla[clave][1] += 1
    sesgos = {}
    for p in pares:
        s_tot, n_tot = total[(p.codigo_estacion, p.dias)]
        s_mes, n_mes = por_mes[(p.codigo_estacion, p.dias, p.fecha.year, p.fecha.month)]
        n = n_tot - n_mes
        sesgos[p] = (s_tot - s_mes) / n if n >= MINIMO_PARES_SESGO else 0.0
    return sesgos

def _climatologia(observadas: Dict[str, Dict[date, float]]) -> Dict[Tuple[str, int, int], float]:
    """(estación, año, mes) → promedio de la mínima de ese mes en los OTROS años."""
    sumas: Dict[Tuple, List[float]] = defaultdict(lambda: [0.0, 0])
    for estacion, dias in observadas.items():
        for fecha, valor in dias.items():
            clave = (estacion, fecha.year, fecha.month)
            sumas[clave][0] += valor
            sumas[clave][1] += 1
    resultado = {}
    for (estacion, anio, mes) in sumas:
        otros = [v for (e, a, m), v in sumas.items() if e == estacion and m == mes and a != anio]
        n = sum(o[1] for o in otros)
        if n >= 15:
            resultado[(estacion, anio, mes)] = sum(o[0] for o in otros) / n
    return resultado

def predicciones(pares: List[Par], observadas: Dict[str, Dict[date, float]]) -> List[Dict]:
    """Para cada par, lo que dijo cada variante. Solo quedan los pares que tienen las cinco."""
    sesgos = _sesgos_fuera_del_mes(pares)
    clima = _climatologia(observadas)
    filas = []
    for p in pares:
        anterior = observadas.get(p.codigo_estacion, {}).get(p.fecha - timedelta(days=p.dias + 1))
        climatologia = clima.get((p.codigo_estacion, p.fecha.year, p.fecha.month))
        if anterior is None or climatologia is None:
            continue
        altitud = a_estacion(p)
        filas.append({
            "par": p,
            "gfs_crudo": p.tmin_celda,
            "gfs_altitud": altitud,
            "gfs_altitud_sesgo": altitud - sesgos[p],
            "persistencia": anterior,
            "climatologia": climatologia,
        })
    return filas

def errores(filas: Iterable[Dict], variante: str) -> Dict[str, float]:
    e = [f[variante] - f["par"].observada for f in filas]
    if not e:
        return {"n": 0}
    return {
        "n": len(e),
        "sesgo": round(sum(e) / len(e), 2),
        "mae": round(sum(abs(x) for x in e) / len(e), 2),
        "rmse": round(math.sqrt(sum(x * x for x in e) / len(e)), 2),
    }

def curva_eventos(filas: List[Dict], variante: str, umbral_evento: float) -> List[Dict]:
    """
    Si se avisara cuando el pronóstico baje de U, ¿cuántas noches frías se anticipan?
    · pod (anticipadas): de las noches que SÍ fueron frías, qué parte se avisó
    · far (falsas alarmas): de los avisos, qué parte no fue una noche fría
    · csi: aciertos / (aciertos + perdidas + falsas), un solo número para comparar
    """
    curva = []
    for u in UMBRALES_ALERTA:
        a = p = f = 0
        for fila in filas:
            fria = fila["par"].observada <= umbral_evento
            aviso = fila[variante] <= u
            a += fria and aviso
            p += fria and not aviso
            f += aviso and not fria
        curva.append({
            "umbral": u, "aciertos": a, "perdidas": p, "falsas": f,
            "pod": round(a / (a + p), 3) if a + p else None,
            "far": round(f / (a + f), 3) if a + f else None,
            "csi": round(a / (a + p + f), 3) if a + p + f else None,
        })
    return curva

def mejor_umbral(curva: List[Dict], pod_min: float, far_max: float) -> Optional[Dict]:
    """El umbral de aviso que más acierta (CSI) entre los que cumplen el mínimo de anticipadas y el máximo de falsas."""
    validos = [c for c in curva if c["pod"] is not None and c["far"] is not None
               and c["pod"] >= pod_min and c["far"] <= far_max]
    return max(validos, key=lambda c: c["csi"]) if validos else None
