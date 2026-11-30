from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from src.domain.clima_entities import Campo, corregir_por_altitud

HORA_INICIO_DIA_UTC = 6
HORAS_POR_DIA = 24
LECTURAS_INSTANTANEAS_POR_DIA = 8
HORAS_NOCHE_UTC = {6, 9, 12}
NOCHE_UTC = (6, 12)

@dataclass(frozen=True)
class Tramo:
    """Un intervalo [inicio, fin) sin solapamientos, con el valor ya listo para sumar o comparar."""
    inicio_h: int
    fin_h: int
    valores: Dict[str, float]

def dia_agricola(instante_utc: datetime) -> date:
    return (instante_utc - timedelta(hours=HORA_INICIO_DIA_UTC)).date()

def _medio(corrida: datetime, inicio_h: float, fin_h: float) -> datetime:
    return corrida + timedelta(hours=(inicio_h + fin_h) / 2)

def tramos_acumulados(campos: Iterable[Campo]) -> List[Tramo]:
    """
    Acumulados con ventanas que se reinician: dentro de cada grupo (mismo inicio) se resta
    el anterior. [0-3, 0-6] → [0-3, 3-6]. Un valor negativo por redondeo del GRIB se lleva a 0.

    GFS publica la lluvia DOS veces en cada archivo: la del balde de 6 h ("6-9 h") y el total
    desde el inicio de la corrida ("0-9 h"). Las dos describen las mismas horas, así que solo
    se puede usar una. Se prefiere el grupo que más horas cubre (el total desde la hora 0) y
    los demás solo rellenan huecos que ese no cubra, nunca horas ya contadas.
    """
    por_inicio: Dict[int, List[Campo]] = defaultdict(list)
    for c in campos:
        por_inicio[c.inicio_h].append(c)

    grupos: List[List[Tramo]] = []
    for inicio, grupo in por_inicio.items():
        tramos_grupo: List[Tramo] = []
        anterior_fin, anterior = inicio, None
        for c in sorted(grupo, key=lambda x: x.fin_h):
            if c.fin_h <= anterior_fin:
                continue
            if anterior is None:
                valores = dict(c.valores)
            else:
                valores = {k: max(0.0, v - anterior.get(k, 0.0)) for k, v in c.valores.items()}
            tramos_grupo.append(Tramo(anterior_fin, c.fin_h, valores))
            anterior_fin, anterior = c.fin_h, c.valores
        grupos.append(tramos_grupo)

    elegidos: List[Tramo] = []
    for tramos_grupo in sorted(grupos, key=lambda g: (-_horas(g), g[0].inicio_h if g else 0)):
        for t in tramos_grupo:
            if not any(t.inicio_h < e.fin_h and e.inicio_h < t.fin_h for e in elegidos):
                elegidos.append(t)
    return sorted(elegidos, key=lambda t: t.inicio_h)

def tramos_promedio(campos: Iterable[Campo]) -> List[Tramo]:
    """
    Promedios con ventanas que se reinician. Se convierten a promedio × horas (una integral),
    se restan como acumulados y se devuelven como integral: para el día se suma y se divide por 24.
    """
    integrales = [
        Campo(c.variable, "accum", c.inicio_h, c.fin_h,
              {k: v * (c.fin_h - c.inicio_h) for k, v in c.valores.items()})
        for c in campos
    ]
    return tramos_acumulados(integrales)

def tramos_extremos(campos: Iterable[Campo]) -> List[Tramo]:
    """Mínima o máxima: de cada grupo (mismo inicio) se usa la ventana más larga."""
    mas_larga: Dict[int, Campo] = {}
    for c in campos:
        if c.inicio_h not in mas_larga or c.fin_h > mas_larga[c.inicio_h].fin_h:
            mas_larga[c.inicio_h] = c
    tramos = [Tramo(c.inicio_h, c.fin_h, dict(c.valores)) for c in mas_larga.values()]
    tramos.sort(key=lambda t: t.inicio_h)
    for a, b in zip(tramos, tramos[1:]):
        if b.inicio_h < a.fin_h:
            raise ValueError(f"Ventanas de extremos solapadas: {a.inicio_h}-{a.fin_h} y {b.inicio_h}-{b.fin_h}")
    return tramos

def _por_dia(corrida: datetime, tramos: List[Tramo]) -> Dict[date, List[Tramo]]:
    dias: Dict[date, List[Tramo]] = defaultdict(list)
    for t in tramos:
        dias[dia_agricola(_medio(corrida, t.inicio_h, t.fin_h))].append(t)
    return dias

def _horas(tramos: List[Tramo]) -> int:
    return sum(t.fin_h - t.inicio_h for t in tramos)

def agregar_por_dia(
    corrida: datetime,
    campos: List[Campo],
    altitud_municipio: Dict[str, Optional[float]],
) -> Tuple[List[dict], Dict[str, object]]:
    """
    Devuelve las filas para clima.pronostico_diario_municipio (solo días completos) y un
    diagnóstico con los días descartados y por qué.
    """
    if corrida.tzinfo is None:
        corrida = corrida.replace(tzinfo=timezone.utc)

    def de(variable: str, *tipos: str) -> List[Campo]:
        return [c for c in campos if c.variable == variable and c.tipo in tipos]

    tmin_dias = _por_dia(corrida, tramos_extremos(de("tmin", "min")))
    tmax_dias = _por_dia(corrida, tramos_extremos(de("tmax", "max")))
    lluvia_dias = _por_dia(corrida, tramos_acumulados(de("lluvia", "accum")))
    nubes_dias = _por_dia(corrida, tramos_promedio(de("nubosidad", "avg")))
    radiacion_dias = _por_dia(corrida, tramos_promedio(de("radiacion", "avg")))

    instantes: Dict[date, Dict[int, Dict[str, Campo]]] = defaultdict(lambda: defaultdict(dict))
    for c in campos:
        if c.tipo == "instant" and c.variable in ("tmp", "rh", "u", "v"):
            momento = corrida + timedelta(hours=c.fin_h)
            instantes[dia_agricola(momento)][c.fin_h][c.variable] = c

    altitud_celda = next((c.valores for c in campos if c.variable == "altitud"), {})
    codigos = sorted(altitud_municipio)

    filas, descartados = [], {}
    for dia in sorted(set(tmin_dias) | set(tmax_dias) | set(lluvia_dias)):
        lecturas = instantes.get(dia, {})
        cobertura = {
            "tmin_h": _horas(tmin_dias.get(dia, [])),
            "tmax_h": _horas(tmax_dias.get(dia, [])),
            "lluvia_h": _horas(lluvia_dias.get(dia, [])),
            "lecturas": sum(1 for v in lecturas.values() if "tmp" in v),
        }
        if (cobertura["tmin_h"], cobertura["tmax_h"], cobertura["lluvia_h"]) != (HORAS_POR_DIA,) * 3 \
                or cobertura["lecturas"] < LECTURAS_INSTANTANEAS_POR_DIA:
            descartados[dia.isoformat()] = cobertura
            continue

        inicio_dia = datetime(dia.year, dia.month, dia.day, HORA_INICIO_DIA_UTC, tzinfo=timezone.utc)
        anticipacion_h = int((inicio_dia - corrida).total_seconds() // 3600)
        horas_lectura = sorted(lecturas)
        horas_noche = [h for h in horas_lectura
                       if (corrida + timedelta(hours=h)).hour in HORAS_NOCHE_UTC]
        nubes = nubes_dias.get(dia, [])
        nubes_noche = [t for t in nubes
                       if NOCHE_UTC[0] <= _medio(corrida, t.inicio_h, t.fin_h).hour < NOCHE_UTC[1]]
        radiacion = radiacion_dias.get(dia, [])

        for codigo in codigos:
            tmin = min(t.valores[codigo] for t in tmin_dias[dia])
            tmax = max(t.valores[codigo] for t in tmax_dias[dia])
            temps = [lecturas[h]["tmp"].valores[codigo] for h in horas_lectura if "tmp" in lecturas[h]]
            tmedia = sum(temps) / len(temps)

            humedades = [lecturas[h]["rh"].valores[codigo] for h in horas_lectura if "rh" in lecturas[h]]
            vientos = {
                h: math.hypot(lecturas[h]["u"].valores[codigo], lecturas[h]["v"].valores[codigo])
                for h in horas_lectura if "u" in lecturas[h] and "v" in lecturas[h]
            }
            vientos_noche = [vientos[h] for h in horas_noche if h in vientos]

            ajuste = corregir_por_altitud(0.0, altitud_municipio.get(codigo), altitud_celda.get(codigo))
            corregir = (lambda t: round(t + ajuste, 2)) if ajuste is not None else (lambda t: None)

            filas.append({
                "codigo_divipola": codigo,
                "fecha_local": dia,
                "anticipacion_h": anticipacion_h,
                "tmin_c": round(tmin, 2),
                "tmax_c": round(tmax, 2),
                "tmedia_c": round(tmedia, 2),
                "tmin_corregida_c": corregir(tmin),
                "tmax_corregida_c": corregir(tmax),
                "tmedia_corregida_c": corregir(tmedia),
                "ajuste_altitud_c": round(ajuste, 2) if ajuste is not None else None,
                "altitud_celda_m": _redondear(altitud_celda.get(codigo), 1),
                "altitud_municipio_m": _redondear(altitud_municipio.get(codigo), 1),
                "lluvia_mm": round(sum(t.valores[codigo] for t in lluvia_dias[dia]), 2),
                "humedad_media_pct": _promedio(humedades),
                "humedad_min_pct": _redondear(min(humedades), 2) if humedades else None,
                "viento_medio_ms": _promedio(list(vientos.values())),
                "viento_max_ms": _redondear(max(vientos.values()), 2) if vientos else None,
                "viento_noche_ms": _promedio(vientos_noche),
                "nubosidad_media_pct": _redondear(sum(t.valores[codigo] for t in nubes) / _horas(nubes), 2)
                if _horas(nubes) == HORAS_POR_DIA else None,
                "nubosidad_noche_pct": _redondear(sum(t.valores[codigo] for t in nubes_noche) / _horas(nubes_noche), 2)
                if nubes_noche else None,
                "radiacion_mj_m2": _redondear(sum(t.valores[codigo] for t in radiacion) * 3600 / 1e6, 2)
                if _horas(radiacion) == HORAS_POR_DIA else None,
            })

    return filas, {"dias_guardados": len({f["fecha_local"] for f in filas}), "dias_descartados": descartados}

def _redondear(valor: Optional[float], decimales: int) -> Optional[float]:
    return round(valor, decimales) if valor is not None else None

def _promedio(valores: List[float]) -> Optional[float]:
    return round(sum(valores) / len(valores), 2) if valores else None
