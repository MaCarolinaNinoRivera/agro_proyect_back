from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.application.validacion_use_case import CRITERIOS
from src.ml.helada import modelos as M
from src.ml.helada.evaluacion import (
    UMBRALES_PROBABILIDAD, UMBRALES_TEMPERATURA, confiabilidad, errores, mejor_umbral,
)
from src.ml.helada.variables import (
    VARIABLES_CON_ESTACION, VARIABLES_CON_ESTACION_SIN_NOCHE, VARIABLES_SIN_ESTACION,
)

logger = logging.getLogger(__name__)

REFERENCIAS = {
    "gfs_crudo": "gfs_tmin_crudo",
    "gfs_altitud": "gfs_tmin_estacion",
    "gfs_altitud_sesgo": "gfs_altitud_sesgo",
    "climatologia": "climatologia_tmin",
    "persistencia": "persistencia_tmin",
}
EVENTOS = {"3c": 3.0, "2c": 2.0, "0c": 0.0}
GRUPOS_SIN_ESTACION = 5

def _importancia(modelo, variables: List[str]) -> List[Dict[str, Any]]:
    ganancia = modelo.booster_.feature_importance(importance_type="gain")
    total = float(ganancia.sum()) or 1.0
    orden = sorted(zip(variables, ganancia), key=lambda x: -x[1])
    return [{"variable": v, "porcentaje": round(100 * float(g) / total, 1)} for v, g in orden]

def arboles(tr: pd.DataFrame, variables, objetivo: str, clasificacion: bool, pliegues) -> int:
    X, y = tr[variables], tr[objetivo].to_numpy()
    usables = [(a, b) for a, b in pliegues if not clasificacion or (y[a].sum() >= 10 and y[b].sum() >= 10)]
    if not usables:
        return 500
    return int(np.mean([M.arboles_con_parada_temprana(clasificacion, X.iloc[a], y[a], X.iloc[b], y[b])
                        for a, b in usables]))

def entrenar_clasificadores(tr: pd.DataFrame, variables, objetivo: str) -> Dict[str, Any]:
    """LightGBM con calibración sigmoide e isotónica, y regresión logística (sigmoide)."""
    X, y = tr[variables], tr[objetivo].to_numpy()
    pliegues = M.pliegues_por_anio(tr["anio_agricola"].to_numpy(), tr["codigo_estacion"].to_numpy())
    pliegues = [(a, b) for a, b in pliegues if y[a].sum() >= 10 and y[b].sum() >= 10]
    n = arboles(tr, variables, objetivo, True, pliegues)
    lgbm = lambda: M.lgbm_clasificacion(n)
    return {
        "lightgbm_sigmoide": M.calibrado_por_anios(lgbm, X, y, pliegues, "sigmoid"),
        "lightgbm_isotonica": M.calibrado_por_anios(lgbm, X, y, pliegues, "isotonic"),
        "logistica": M.calibrado_por_anios(M.logistica, X, y, pliegues, "sigmoid"),
    }

def _sin_estacion(tr: pd.DataFrame, te: pd.DataFrame) -> Optional[Dict[str, Any]]:
    estaciones = te["codigo_estacion"].unique()
    if len(estaciones) < GRUPOS_SIN_ESTACION:
        return None
    from sklearn.model_selection import GroupKFold
    pred = np.full(len(te), np.nan)
    for _, fuera in GroupKFold(n_splits=GRUPOS_SIN_ESTACION).split(te, groups=te["codigo_estacion"]):
        nunca_vistas = set(te.iloc[fuera]["codigo_estacion"])
        entreno = tr[~tr["codigo_estacion"].isin(nunca_vistas)]
        m = M.lgbm_regresion(500).fit(entreno[VARIABLES_SIN_ESTACION], entreno["observada"])
        pred[fuera] = m.predict(te.iloc[fuera][VARIABLES_SIN_ESTACION])
    obs = te["observada"].to_numpy()
    return {"modelo": errores(pred, obs), "gfs_altitud": errores(te["gfs_tmin_estacion"].to_numpy(), obs),
            "eventos_3c": mejor_umbral(pred, obs <= 3.0, UMBRALES_TEMPERATURA, True)}

def ejecutar_noche(df: pd.DataFrame, corte: date, fin_prueba: date) -> Dict[str, Any]:
    tr = df[df["fecha_local"] < pd.Timestamp(corte)].reset_index(drop=True)
    te = df[(df["fecha_local"] >= pd.Timestamp(corte))
            & (df["fecha_local"] < pd.Timestamp(fin_prueba))].reset_index(drop=True)
    if tr.empty or te.empty:
        raise RuntimeError(f"Corte {corte}: hace falta información antes y después del corte.")
    logger.info("Noche · corte %s: entrenamiento %s filas (%s frías) · prueba %s filas (%s frías)",
                corte, len(tr), int(tr["evento_frio"].sum()), len(te), int(te["evento_frio"].sum()))

    pliegues = M.pliegues_por_anio(tr["anio_agricola"].to_numpy(), tr["codigo_estacion"].to_numpy())
    n = arboles(tr, VARIABLES_CON_ESTACION, "observada", False, pliegues)
    reg = {
        "ridge": M.ridge().fit(tr[VARIABLES_CON_ESTACION], tr["observada"]),
        "lightgbm": M.lgbm_regresion(n).fit(tr[VARIABLES_CON_ESTACION], tr["observada"]),
        "lightgbm_sin_noche": M.lgbm_regresion(n).fit(tr[VARIABLES_CON_ESTACION_SIN_NOCHE], tr["observada"]),
    }
    clas = entrenar_clasificadores(tr, VARIABLES_CON_ESTACION, "evento_frio")

    pred = {k: te[c].to_numpy() for k, c in REFERENCIAS.items()}
    pred["ridge"] = reg["ridge"].predict(te[VARIABLES_CON_ESTACION])
    pred["lightgbm"] = reg["lightgbm"].predict(te[VARIABLES_CON_ESTACION])
    pred["lightgbm_sin_noche"] = reg["lightgbm_sin_noche"].predict(te[VARIABLES_CON_ESTACION_SIN_NOCHE])
    prob = {k: c.predict_proba(te[VARIABLES_CON_ESTACION])[:, 1] for k, c in clas.items()}

    comparable = np.all([~np.isnan(v) for v in pred.values()], axis=0)
    r: Dict[str, Any] = {
        "corte": str(corte), "fin_prueba": str(fin_prueba),
        "filas": {"entrenamiento": len(tr), "prueba": len(te), "comparables": int(comparable.sum())},
        "importancia_lightgbm": _importancia(reg["lightgbm"], VARIABLES_CON_ESTACION)[:8],
        "por_anticipacion": {},
    }
    for dias in (0, 1, 2):
        m = comparable & (te["dias"].to_numpy() == dias)
        if not m.any():
            continue
        obs = te["observada"].to_numpy()[m]
        frio = obs <= 3.0
        seca = m & te["fecha_local"].dt.month.isin([12, 1, 2]).to_numpy()
        r["por_anticipacion"][dias] = {
            "n": int(m.sum()),
            "eventos_medidos": {k: int((obs <= u).sum()) for k, u in EVENTOS.items()},
            "errores": {k: errores(v[m], obs) for k, v in pred.items()},
            "temporada_seca": {k: errores(pred[k][seca], te["observada"].to_numpy()[seca])
                               for k in ("gfs_altitud_sesgo", "lightgbm", "lightgbm_sin_noche")} if seca.any() else {},
            "avisos_temperatura": {ev: {k: mejor_umbral(v[m], obs <= u, UMBRALES_TEMPERATURA, True)
                                        for k, v in pred.items()} for ev, u in EVENTOS.items()},
            "avisos_probabilidad_3c": {k: mejor_umbral(v[m], frio, UMBRALES_PROBABILIDAD, False) for k, v in prob.items()},
            "confiabilidad_3c": {k: confiabilidad(v[m], frio) for k, v in prob.items()},
        }
    r["sin_estacion"] = _sin_estacion(tr, te[te["dias"] == CRITERIOS["anticipacion_dias"]].reset_index(drop=True))
    r["veredicto"] = veredicto(r)
    return r

def veredicto(r: Dict[str, Any]) -> Dict[str, Any]:
    b = r["por_anticipacion"].get(CRITERIOS["anticipacion_dias"])
    if not b:
        return {"valor": "insuficiente", "razones": ["No hay prueba para la noche siguiente."]}
    if b["eventos_medidos"]["3c"] < CRITERIOS["eventos_minimos"]:
        return {"valor": "insuficiente", "razones": [f"Solo {b['eventos_medidos']['3c']} noches frías en la prueba."]}
    e = b["errores"]
    elegido = min(("ridge", "lightgbm"), key=lambda k: e[k]["mae"])
    razones = []
    if e[elegido]["mae"] > CRITERIOS["mae_maximo_c"]:
        razones.append(f"Error {e[elegido]['mae']} °C (máximo {CRITERIOS['mae_maximo_c']}).")
    for ref in REFERENCIAS:
        if e[elegido]["mae"] >= e[ref]["mae"]:
            razones.append(f"No le gana a '{ref}' ({e[elegido]['mae']} contra {e[ref]['mae']} °C).")
    aviso = None
    for k, c in b["confiabilidad_3c"].items():
        cumple = b["avisos_probabilidad_3c"][k]["cumple"]
        if cumple and c["calibrada"]:
            aviso = {"tipo": "probabilidad", "modelo": k, **cumple}
            break
    if aviso is None and b["avisos_temperatura"]["3c"][elegido]["cumple"]:
        aviso = {"tipo": "temperatura", "modelo": elegido, **b["avisos_temperatura"]["3c"][elegido]["cumple"]}
    if aviso is None:
        razones.append("Ningún aviso anticipa el 75 % de las noches ≤ 3 °C con ≤ 50 % de falsas alarmas.")
    return {"valor": "pasa" if not razones else "no_pasa", "razones": razones, "modelo": elegido, "aviso": aviso}
