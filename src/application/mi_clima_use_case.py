from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("America/Bogota")
DIAS_SEMANA = 7
DIAS_MES = 30
DIAS_PROXIMOS = 3
DIAS_SESGO = 365
ERROR_TIPICO_PRONOSTICO_C = 1.2
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
ATRIBUCION = "Datos medidos: IDEAM (CC BY-SA 4.0). Pronóstico: GFS de NOAA, corregido por Mi Campo Contactar."

def hoy_local() -> date:
    return datetime.now(ZONA).date()

class MiClimaUseCase:
    def __init__(self, repo):
        self.repo = repo

    def calcular(self, hoy: Optional[date] = None) -> Dict[str, Any]:
        hoy = hoy or hoy_local()
        normales_n = self.repo.recalcular_normales()
        sesgos_n = self.repo.recalcular_sesgos(hoy - timedelta(days=DIAS_SESGO))

        municipios = self.repo.municipios()
        estaciones = sorted({m["codigo_estacion"] for m in municipios if m["codigo_estacion"]})
        obs = self.repo.observaciones_recientes(estaciones, hoy - timedelta(days=DIAS_MES + 2))
        ultimas = self.repo.ultimas_mediciones(estaciones, hoy - timedelta(days=DIAS_MES))
        normales, sesgos = self.repo.normales(), self.repo.sesgos()
        proximos = self.repo.pronostico_proximos(hoy + timedelta(days=1), hoy + timedelta(days=DIAS_PROXIMOS))

        filas = [self._resumen(m, hoy, obs, ultimas, normales, sesgos, proximos) for m in municipios]
        self.repo.guardar_resumenes(filas)
        return {"normales": normales_n, "estaciones_con_sesgo": sesgos_n, "municipios": len(filas),
                "con_estacion": sum(1 for f in filas if f["codigo_estacion"]),
                "con_dato_de_anoche": sum(1 for f in filas if f["anoche_fecha"] == hoy)}

    def _resumen(self, m, hoy, obs, ultimas, normales, sesgos, proximos) -> Dict[str, Any]:
        e = m["codigo_estacion"]
        dias = obs.get(e, {}) if e else {}
        normal = normales.get((e, hoy.month), {}) if e else {}
        f: Dict[str, Any] = {
            "codigo_divipola": m["codigo_divipola"], "codigo_estacion": e,
            "estacion_nombre": m["estacion_nombre"], "estacion_distancia_km": m["distancia_km"],
            "estacion_dif_altitud_m": m["diferencia_altitud_m"], "ultima_medicion": ultimas.get(e),
            "anoche_fecha": None, "anoche_tmin_c": None, "anoche_tmin_es_cero": None,
            "ayer_tmax_c": None, "ayer_lluvia_mm": None,
            "semana_noches": 0, "semana_tmin_media_c": None, "semana_tmin_normal_c": normal.get("tmin_media_c"),
            "semana_lluvia_mm": None, "semana_lluvia_normal_mm": None,
            "mes_lluvia_mm": None, "mes_lluvia_normal_mm": None, "tendencia": [],
            "normal_mes": hoy.month, "normal_noches_3c": normal.get("noches_3c"), "normal_anios": normal.get("anios"),
        }

        for d in (hoy, hoy - timedelta(days=1)):
            o = dias.get(d)
            if o and o["tmin_valida"]:
                f.update(anoche_fecha=d, anoche_tmin_c=o["tmin_c"], anoche_tmin_es_cero=o["tmin_c"] <= 0)
                break
        ayer = dias.get(hoy - timedelta(days=1))
        if ayer:
            f["ayer_tmax_c"] = ayer["tmax_c"] if ayer["tmax_valida"] else None
            f["ayer_lluvia_mm"] = ayer["lluvia_mm"] if ayer["lluvia_valida"] else None

        semana = [hoy - timedelta(days=i) for i in range(DIAS_SEMANA - 1, -1, -1)]
        minimas = [(d, dias[d]["tmin_c"]) for d in semana if d in dias and dias[d]["tmin_valida"]]
        f["tendencia"] = [{"fecha": d.isoformat(), "tmin_c": t} for d, t in minimas]
        f["semana_noches"] = len(minimas)
        if minimas:
            f["semana_tmin_media_c"] = round(sum(t for _, t in minimas) / len(minimas), 2)
        lluvia_diaria_normal = normal.get("lluvia_diaria_media_mm")
        for clave, n_dias in (("semana", DIAS_SEMANA), ("mes", DIAS_MES)):
            medidos = [dias[d]["lluvia_mm"] for d in (hoy - timedelta(days=i) for i in range(1, n_dias + 1))
                       if d in dias and dias[d]["lluvia_valida"]]
            if len(medidos) >= n_dias * 0.7:
                f[f"{clave}_lluvia_mm"] = round(sum(medidos), 1)
                if lluvia_diaria_normal is not None:
                    f[f"{clave}_lluvia_normal_mm"] = round(lluvia_diaria_normal * len(medidos), 1)

        sesgo = sesgos.get(e, 0.0) if e else 0.0
        f["proximos"] = [
            {"fecha": p["fecha"].isoformat(),
             "tmin_c": round(p["tmin_c"] - sesgo, 1) if p["tmin_c"] is not None else None,
             "tmax_c": round(p["tmax_c"] - sesgo, 1) if p["tmax_c"] is not None else None,
             "lluvia_mm": p["lluvia_mm"], "corregido_con_estacion": bool(e and e in sesgos)}
            for p in proximos.get(m["codigo_divipola"], [])
        ]
        return f

    def para_usuario(self, usuario_id: str, ahora: Optional[datetime] = None) -> Dict[str, Any]:
        codigo = self.repo.municipio_de_usuario(usuario_id)
        if not codigo:
            return {"disponible": False, "mensaje": "Elige el municipio de tu finca para ver el clima de tu zona."}
        r = self.repo.resumen(codigo)
        if not r:
            return {"disponible": False, "mensaje": "Todavía no hay datos del clima de tu municipio."}
        return {"disponible": True, "municipio": r["municipio"].title(), "codigo_divipola": codigo,
                "frases": frases(r, self.repo.oni_actual(), ahora or datetime.now(timezone.utc)),
                "datos": r, "atribucion": ATRIBUCION}

def _num(t: float) -> str:
    return f"{t:.0f}" if abs(t - round(t)) < 0.05 else f"{t:.1f}".replace(".", ",")

def _comparar_lluvia(medida: float, normal: float) -> str:
    if normal < 1:
        return "sin lluvia, como es usual" if medida < 1 else f"llovió {_num(medida)} mm, en una época que suele ser seca"
    proporcion = medida / normal
    texto = ("mucho menos de lo usual" if proporcion < 0.5 else "un poco menos de lo usual" if proporcion < 0.8
             else "lo usual" if proporcion <= 1.25 else "más de lo usual" if proporcion <= 2 else "mucho más de lo usual")
    return f"llovió {_num(medida)} mm, {texto}"

def frases(r: Dict[str, Any], oni: Optional[Dict[str, Any]], ahora: datetime) -> Dict[str, Optional[str]]:
    mes = MESES[(r.get("normal_mes") or 1) - 1]
    out: Dict[str, Optional[str]] = {"anoche": None, "semana": None, "proximos": None, "normal": None,
                                     "temporada": None, "fuente": None}

    if r.get("anoche_tmin_c") is not None:
        cuando = "Anoche" if r["anoche_fecha"] == ahora.astimezone(ZONA).date() else "La última noche medida"
        valor = "0 °C o menos (posible helada)" if r["anoche_tmin_es_cero"] else f"{_num(r['anoche_tmin_c'])} °C"
        texto = f"{cuando}: {valor} de mínima."
        if r.get("ayer_lluvia_mm") is not None:
            texto += " Ayer no llovió." if r["ayer_lluvia_mm"] < 0.5 else f" Ayer llovió {_num(r['ayer_lluvia_mm'])} mm."
        out["anoche"] = texto

    partes = []
    if r.get("semana_noches", 0) >= 4 and r.get("semana_tmin_normal_c") is not None:
        diferencia = r["semana_tmin_media_c"] - r["semana_tmin_normal_c"]
        partes.append(f"noches normales para {mes}" if abs(diferencia) < 1 else
                      f"noches {_num(abs(diferencia))} °C más {'frías' if diferencia < 0 else 'calientes'} de lo normal")
    if r.get("semana_lluvia_mm") is not None and r.get("semana_lluvia_normal_mm") is not None:
        partes.append(_comparar_lluvia(r["semana_lluvia_mm"], r["semana_lluvia_normal_mm"]))
    if partes:
        out["semana"] = "Esta semana: " + "; ".join(partes) + "."

    minimas = [p["tmin_c"] for p in (r.get("proximos") or []) if p.get("tmin_c") is not None]
    if minimas:
        lo, hi = min(minimas), max(minimas)
        rango = f"cerca de {_num(round(lo))} °C" if round(lo) == round(hi) else f"entre {_num(round(lo))} y {_num(round(hi))} °C"
        out["proximos"] = f"Próximos días: mínimas {rango} (pronóstico; puede variar unos {_num(ERROR_TIPICO_PRONOSTICO_C)} °C)."

    if r.get("normal_noches_3c") is not None and r.get("normal_anios"):
        frac, anios = r["normal_noches_3c"], int(r["normal_anios"])
        base = f"según {anios} {'año' if anios == 1 else 'años'} de datos"
        out["normal"] = (f"En {mes}, en tu zona, casi nunca baja de 3 °C ({base})." if frac < 0.03 else
                         f"En {mes}, en tu zona, cerca de 1 de cada {max(2, round(1 / frac))} noches baja de 3 °C ({base}).")

    if oni and oni.get("oni") is not None:
        valor = oni["oni"]
        if valor >= 0.5:
            out["temporada"] = "El Pacífico está en El Niño: en la región andina suelen venir meses más secos y noches más frías."
        elif valor <= -0.5:
            out["temporada"] = "El Pacífico está en La Niña: en la región andina suele llover más de lo normal."
        else:
            out["temporada"] = "El Pacífico está neutral: ni El Niño ni La Niña."

    if r.get("estacion_nombre"):
        partes = [f"Estación {r['estacion_nombre'].split('[')[0].strip().title()}"]
        km = r.get("estacion_distancia_km")
        if km is not None:
            partes.append("en tu municipio" if km < 1 else f"a {_num(round(km))} km")
        dif = r.get("estacion_dif_altitud_m")
        if dif is not None and abs(dif) >= 50:
            partes.append(f"{_num(abs(dif))} m más {'alta' if dif > 0 else 'baja'}")
        if r.get("ultima_medicion"):
            horas = (ahora - r["ultima_medicion"]).total_seconds() / 3600
            partes.append("medido hace menos de una hora" if horas < 1 else
                          f"medido hace {_num(round(horas))} h" if horas < 48 else f"último dato hace {_num(round(horas / 24))} días")
        out["fuente"] = " · ".join(partes)
    else:
        out["fuente"] = ("Tu municipio no tiene una estación del IDEAM que lo represente bien: "
                         "solo mostramos el pronóstico.")
    return out
