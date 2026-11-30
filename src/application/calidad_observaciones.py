from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

COLOMBIA_UTC = timedelta(hours=-5)
HORA_INICIO_DIA_LOCAL = 1
HORAS_MADRUGADA = set(range(1, 8))
HORAS_MEDIODIA = set(range(10, 17))
MINIMO_HORAS_VENTANA = 6
MINIMO_HORAS_MEDIA = 20
MINIMO_HORAS_LLUVIA = 23
TEMPERATURA_POSIBLE = (-15.0, 45.0)
SALTO_MAXIMO_C = 8.0
CERO_HORA_ENTERA_MAX_C = 0.5
CERO_LEJOS_DE_LA_MEDIA_C = 3.0
RANGO_MINIMO_DIA_C = 1.0
LLUVIA_MAXIMA_HORA_MM = 100.0

@dataclass
class DiaEstacion:
    codigo_estacion: str
    fecha_local: date
    tmin_c: Optional[float] = None
    tmax_c: Optional[float] = None
    tmedia_c: Optional[float] = None
    horas_temperatura: int = 0
    lluvia_mm: Optional[float] = None
    horas_lluvia: int = 0
    tmin_valida: bool = False
    tmax_valida: bool = False
    lluvia_valida: bool = False
    problemas: List[str] = field(default_factory=list)

def hora_local(hora_utc: datetime) -> datetime:
    return (hora_utc + COLOMBIA_UTC).replace(tzinfo=None)

def dia_agricola(hora_utc: datetime) -> date:
    return (hora_local(hora_utc) - timedelta(hours=HORA_INICIO_DIA_LOCAL)).date()

def _sensor_principal(filas: List[dict]) -> List[dict]:
    """Si la estación tiene varios sensores de la misma variable, se usa el que más horas reporta."""
    if not filas:
        return []
    principal, _ = Counter(f["codigo_sensor"] for f in filas).most_common(1)[0]
    return [f for f in filas if f["codigo_sensor"] == principal]

def _lecturas_normales(filas: List[dict]) -> int:
    return Counter(f["lecturas"] for f in filas).most_common(1)[0][0] if filas else 1

def _horas_temperatura_validas(filas: List[dict], avisos: Dict[date, Counter]) -> List[dict]:
    normales = _lecturas_normales(filas)
    minimas = max(1, math.ceil(normales * 0.5))
    validas: List[dict] = []
    anterior: Optional[dict] = None
    for f in sorted(filas, key=lambda x: x["hora_utc"]):
        dia = dia_agricola(f["hora_utc"])
        mn, mx, md = f["minimo"], f["maximo"], f["media"]
        if f["lecturas"] < minimas:
            avisos[dia]["horas incompletas"] += 1
            continue
        if mn == 0 and mx is not None and mx <= CERO_HORA_ENTERA_MAX_C:
            venia_frio = (anterior is not None
                          and f["hora_utc"] - anterior["hora_utc"] <= timedelta(hours=2)
                          and anterior["media"] <= CERO_LEJOS_DE_LA_MEDIA_C)
            if not venia_frio:
                avisos[dia]["horas enteras en 0 (falla del sensor)"] += 1
                continue
        if mn == 0 and md is not None and md - mn > CERO_LEJOS_DE_LA_MEDIA_C:
            avisos[dia]["cero suelto dentro de la hora"] += 1
            continue
        if mn is None or mx is None or md is None or mn > mx \
                or mn < TEMPERATURA_POSIBLE[0] or mx > TEMPERATURA_POSIBLE[1]:
            avisos[dia]["valores imposibles"] += 1
            continue
        if anterior and f["hora_utc"] - anterior["hora_utc"] == timedelta(hours=1) \
                and abs(md - anterior["media"]) > SALTO_MAXIMO_C:
            avisos[dia]["saltos bruscos"] += 1
            continue
        validas.append(f)
        if not (mn == 0 and mx <= CERO_HORA_ENTERA_MAX_C):
            anterior = f
    return validas

def _horas_lluvia_validas(filas: List[dict], avisos: Dict[date, Counter]) -> List[dict]:
    normales = _lecturas_normales(filas)
    minimas = max(1, math.ceil(normales * 0.8))
    validas = []
    for f in filas:
        dia = dia_agricola(f["hora_utc"])
        if f["lecturas"] < minimas:
            avisos[dia]["horas de lluvia incompletas"] += 1
        elif f["suma"] is None or f["suma"] < 0 or f["suma"] > LLUVIA_MAXIMA_HORA_MM:
            avisos[dia]["lluvia imposible"] += 1
        else:
            validas.append(f)
    return validas

def diarios_de_estacion(codigo_estacion: str, horas: Iterable[dict]) -> List[DiaEstacion]:
    """`horas`: filas de clima.observacion_horaria de UNA estación (temperatura y lluvia)."""
    horas = list(horas)
    avisos: Dict[date, Counter] = defaultdict(Counter)
    temperatura = _horas_temperatura_validas(
        _sensor_principal([h for h in horas if h["variable"] == "temperatura"]), avisos)
    lluvia = _horas_lluvia_validas(
        _sensor_principal([h for h in horas if h["variable"] == "lluvia"]), avisos)

    temp_por_dia: Dict[date, List[dict]] = defaultdict(list)
    for h in temperatura:
        temp_por_dia[dia_agricola(h["hora_utc"])].append(h)
    lluvia_por_dia: Dict[date, List[dict]] = defaultdict(list)
    for h in lluvia:
        lluvia_por_dia[dia_agricola(h["hora_utc"])].append(h)

    dias = []
    for fecha in sorted(set(temp_por_dia) | set(lluvia_por_dia) | set(avisos)):
        d = DiaEstacion(codigo_estacion, fecha)
        t = temp_por_dia.get(fecha, [])
        if t:
            horas_locales = {hora_local(h["hora_utc"]).hour for h in t}
            d.horas_temperatura = len(t)
            d.tmin_c = round(min(h["minimo"] for h in t), 2)
            d.tmax_c = round(max(h["maximo"] for h in t), 2)
            d.tmin_valida = len(horas_locales & HORAS_MADRUGADA) >= MINIMO_HORAS_VENTANA
            d.tmax_valida = len(horas_locales & HORAS_MEDIODIA) >= MINIMO_HORAS_VENTANA
            if len(t) >= MINIMO_HORAS_MEDIA:
                d.tmedia_c = round(sum(h["media"] for h in t) / len(t), 2)
                if d.tmax_c - d.tmin_c < RANGO_MINIMO_DIA_C:
                    d.tmin_valida = d.tmax_valida = False
                    d.tmedia_c = None
                    d.problemas.append("sensor sin variación (posible falla)")
            if not d.tmin_valida and "sensor sin variación (posible falla)" not in d.problemas:
                d.problemas.append("faltan horas de la madrugada")
            if d.tmin_valida and d.tmin_c == 0:
                d.problemas.append("mínima en 0 °C: la fuente no publica negativos, pudo ser menor")
        l = lluvia_por_dia.get(fecha, [])
        if l:
            d.horas_lluvia = len(l)
            d.lluvia_mm = round(sum(h["suma"] for h in l), 2)
            d.lluvia_valida = len(l) >= MINIMO_HORAS_LLUVIA
            if not d.lluvia_valida:
                d.problemas.append(f"lluvia de solo {len(l)} horas")
        d.problemas += [f"{motivo}: {n}" for motivo, n in sorted(avisos.get(fecha, {}).items())]
        dias.append(d)
    return dias
