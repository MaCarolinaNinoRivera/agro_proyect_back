from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict

import numpy as np
import pandas as pd

from src.application.validacion_use_case import CRITERIOS
from src.ml.helada import modelos as M
from src.ml.helada.evaluacion import (
    UMBRALES_PROBABILIDAD, UMBRALES_TEMPERATURA, confiabilidad, errores, mejor_umbral,
)
from src.ml.helada.experimento import arboles, entrenar_clasificadores

logger = logging.getLogger(__name__)

VARIABLES_VENTANA_NOCHE = ["nub_noche_media", "nub_noche_min", "viento_noche_media", "viento_noche_min",
                           "despejado_calma_max", "noches_radiativas"]
VARIABLES_VENTANA = [
    "gfs_min", "gfs_media", "crudo_min", "gfs_bajo3", "gfs_bajo5", *VARIABLES_VENTANA_NOCHE,
    "rocio_min", "dif_rocio_min", "humedad_min_media", "lluvia_total", "radiacion_media", "amplitud_max",
    "altitud_m", "dif_altitud_celda_m", "dia_sin", "dia_cos", "oni", "climatologia_tmin", "persistencia_tmin",
]
VARIABLES_VENTANA_SIN_NOCHE = [v for v in VARIABLES_VENTANA if v not in VARIABLES_VENTANA_NOCHE]
REGLAS = {"gfs_altitud_min": "gfs_min", "gfs_altitud_sesgo_min": "sesgo_min", "gfs_crudo_min": "crudo_min",
          "persistencia": "persistencia_tmin", "climatologia": "climatologia_tmin"}
MINIMO_VENTANAS_FRECUENCIA = 10

def construir_ventanas(df: pd.DataFrame) -> pd.DataFrame:
    d = df[pd.to_datetime(df["corrida"], utc=True).dt.hour == 0].copy()
    d = d.sort_values(["codigo_estacion", "corrida", "dias"])
    d["gfs_bajo3"] = (d["gfs_tmin_estacion"] <= 3).astype(int)
    d["gfs_bajo5"] = (d["gfs_tmin_estacion"] <= 5).astype(int)
    w = d.groupby(["codigo_estacion", "corrida"]).agg(
        noches=("dias", "nunique"), primera=("dias", "min"), fecha=("fecha_local", "min"),
        obs_min=("observada", "min"),
        gfs_min=("gfs_tmin_estacion", "min"), gfs_media=("gfs_tmin_estacion", "mean"),
        sesgo_min=("gfs_altitud_sesgo", "min"), crudo_min=("gfs_tmin_crudo", "min"),
        gfs_bajo3=("gfs_bajo3", "sum"), gfs_bajo5=("gfs_bajo5", "sum"),
        nub_noche_media=("nubosidad_noche_pct", "mean"), nub_noche_min=("nubosidad_noche_pct", "min"),
        viento_noche_media=("viento_noche_ms", "mean"), viento_noche_min=("viento_noche_ms", "min"),
        despejado_calma_max=("despejado_calma", "max"), noches_radiativas=("noche_radiativa", "sum"),
        rocio_min=("punto_rocio_c", "min"), dif_rocio_min=("diferencia_tmin_rocio", "min"),
        humedad_min_media=("humedad_min_pct", "mean"), lluvia_total=("lluvia_mm", "sum"),
        radiacion_media=("radiacion_mj_m2", "mean"), amplitud_max=("amplitud_gfs", "max"),
        altitud_m=("altitud_m", "first"), dif_altitud_celda_m=("dif_altitud_celda_m", "first"),
        oni=("oni", "first"), anio_agricola=("anio_agricola", "first"),
        climatologia_tmin=("climatologia_tmin", "first"),
        persistencia_tmin=("persistencia_tmin", "first"),
    ).reset_index()
    w = w[(w["noches"] == 3) & (w["primera"] == 0)].reset_index(drop=True)
    dia = w["fecha"].dt.dayofyear
    w["dia_sin"], w["dia_cos"] = np.sin(2 * np.pi * dia / 365.25), np.cos(2 * np.pi * dia / 365.25)
    w["evento3"] = (w["obs_min"] <= 3.0).astype(int)
    w["evento2"] = (w["obs_min"] <= 2.0).astype(int)
    return w

def ejecutar_ventana(df: pd.DataFrame, corte: date, fin_prueba: date) -> Dict[str, Any]:
    w = construir_ventanas(df)
    tr = w[w["fecha"] < pd.Timestamp(corte)].reset_index(drop=True)
    te = w[(w["fecha"] >= pd.Timestamp(corte)) & (w["fecha"] < pd.Timestamp(fin_prueba))].reset_index(drop=True)
    if tr.empty or te.empty:
        raise RuntimeError(f"Corte {corte}: no hay ventanas suficientes.")
    logger.info("Ventana · corte %s: entrenamiento %s ventanas (%s con noche fría) · prueba %s (%s)",
                corte, len(tr), int(tr["evento3"].sum()), len(te), int(te["evento3"].sum()))

    tr_mes, te_mes = tr["fecha"].dt.month, te["fecha"].dt.month
    frecuencia = tr.groupby(["codigo_estacion", tr_mes])["evento3"].agg(["mean", "count"])
    frecuencia = frecuencia[frecuencia["count"] >= MINIMO_VENTANAS_FRECUENCIA]["mean"]
    prob = {"frecuencia_historica": frecuencia.reindex(
        pd.MultiIndex.from_arrays([te["codigo_estacion"], te_mes])).to_numpy()}

    pliegues = M.pliegues_por_anio(tr["anio_agricola"].to_numpy(), tr["codigo_estacion"].to_numpy())
    n = arboles(tr, VARIABLES_VENTANA, "obs_min", False, pliegues)
    pred = {k: te[c].to_numpy() for k, c in REGLAS.items()}
    pred["lightgbm"] = M.lgbm_regresion(n).fit(tr[VARIABLES_VENTANA], tr["obs_min"]).predict(te[VARIABLES_VENTANA])
    pred["lightgbm_sin_noche"] = M.lgbm_regresion(n).fit(
        tr[VARIABLES_VENTANA_SIN_NOCHE], tr["obs_min"]).predict(te[VARIABLES_VENTANA_SIN_NOCHE])
    for k, c in entrenar_clasificadores(tr, VARIABLES_VENTANA, "evento3").items():
        prob[k] = c.predict_proba(te[VARIABLES_VENTANA])[:, 1]

    obs, frio = te["obs_min"].to_numpy(), te["evento3"].to_numpy().astype(bool)
    ok = ~np.isnan(te["persistencia_tmin"].to_numpy()) & ~np.isnan(te["climatologia_tmin"].to_numpy())
    r: Dict[str, Any] = {
        "corte": str(corte), "fin_prueba": str(fin_prueba),
        "ventanas": {"entrenamiento": len(tr), "prueba": len(te), "comparables": int(ok.sum())},
        "eventos": {"3c": int(frio[ok].sum()), "2c": int((obs[ok] <= 2).sum())},
        "frecuencia_base": round(float(frio[ok].mean()), 3) if ok.any() else None,
        "errores_minima_3_dias": {k: errores(v[ok], obs[ok]) for k, v in pred.items()},
        "avisos_temperatura": {ev: {k: mejor_umbral(v[ok], obs[ok] <= u, UMBRALES_TEMPERATURA, True)
                                    for k, v in pred.items()} for ev, u in (("3c", 3.0), ("2c", 2.0))},
        "avisos_probabilidad_3c": {},
        "confiabilidad_3c": {},
    }
    for k, v in prob.items():
        m = ok & ~np.isnan(v)
        r["avisos_probabilidad_3c"][k] = mejor_umbral(v[m], frio[m], UMBRALES_PROBABILIDAD, False)
        r["confiabilidad_3c"][k] = confiabilidad(v[m], frio[m])
    r["veredicto"] = veredicto_ventana(r)
    return r

def veredicto_ventana(r: Dict[str, Any]) -> Dict[str, Any]:
    if r["eventos"]["3c"] < CRITERIOS["eventos_minimos"]:
        return {"valor": "insuficiente", "razones": [f"Solo {r['eventos']['3c']} ventanas frías en la prueba."]}
    for k in ("gfs_altitud_sesgo_min", "gfs_altitud_min"):
        c = r["avisos_temperatura"]["3c"][k]["cumple"]
        if c:
            return {"valor": "pasa", "razones": [], "aviso": {"tipo": "regla simple", "modelo": k, **c}}
    c = r["avisos_temperatura"]["3c"]["lightgbm"]["cumple"]
    if c:
        return {"valor": "pasa", "razones": [], "aviso": {"tipo": "temperatura", "modelo": "lightgbm", **c}}
    for k in ("lightgbm_sigmoide", "lightgbm_isotonica", "logistica"):
        c = r["avisos_probabilidad_3c"][k]["cumple"]
        if c and r["confiabilidad_3c"][k]["calibrada"]:
            return {"valor": "pasa", "razones": [], "aviso": {"tipo": "probabilidad", "modelo": k, **c}}
    return {"valor": "no_pasa", "aviso": None,
            "razones": ["Ningún aviso anticipa el 75 % de las ventanas con una noche ≤ 3 °C con ≤ 50 % de falsas alarmas."]}
