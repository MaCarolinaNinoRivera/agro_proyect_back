from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from src.domain.clima_entities import GRADIENTE_C_POR_M

EVENTO_FRIO_C = 3.0
MINIMO_DIAS_CLIMATOLOGIA = 15
VARIABLES_NOCHE = [
    "nubosidad_noche_pct", "nubosidad_media_pct", "viento_noche_ms", "viento_medio_ms",
    "despejado_calma", "noche_radiativa",
]
VARIABLES_SIN_ESTACION = [
    "gfs_tmin_estacion", "gfs_tmax_estacion", "gfs_tmin_crudo", "amplitud_gfs",
    *VARIABLES_NOCHE,
    "humedad_media_pct", "humedad_min_pct", "punto_rocio_c", "diferencia_tmin_rocio",
    "lluvia_mm", "radiacion_mj_m2",
    "altitud_m", "dif_altitud_celda_m", "dia_sin", "dia_cos", "anticipacion_h", "oni",
]
VARIABLES_CON_ESTACION = VARIABLES_SIN_ESTACION + ["climatologia_tmin", "persistencia_tmin"]
VARIABLES_CON_ESTACION_SIN_NOCHE = [v for v in VARIABLES_CON_ESTACION if v not in VARIABLES_NOCHE]
NUBOSIDAD_DESPEJADA_PCT = 20
VIENTO_CALMA_MS = 2.0

def punto_rocio(temperatura_c, humedad_pct):
    """
    Fórmula de Magnus. OJO: con la temperatura y la humedad PROMEDIO del día es una aproximación;
    si muestra señal, conviene traer de GFS el punto de rocío a 2 m (DPT) por hora.
    """
    hr = np.clip(humedad_pct, 1, 100)
    a, b = 17.62, 243.12
    gamma = np.log(hr / 100) + a * temperatura_c / (b + temperatura_c)
    return b * gamma / (a - gamma)

def anio_agricola(fechas: pd.Series) -> pd.Series:
    """Diciembre cuenta con el año siguiente: la temporada de heladas (dic–feb) queda en un solo año."""
    return fechas.dt.year + (fechas.dt.month == 12).astype(int)

def agregar_variables(pares: pd.DataFrame, observadas: pd.DataFrame, oni: pd.DataFrame,
                      corte: date) -> pd.DataFrame:
    """
    `corte`: inicio del periodo de prueba. La climatología y el sesgo de referencia se calculan
    solo con datos anteriores al corte, para que la prueba sea honesta.
    """
    df = pares.copy()
    df["dias"] = (df["anticipacion_h"] // 24).astype(int)
    ajuste = GRADIENTE_C_POR_M * (df["altitud_m"] - df["altitud_celda_m"])
    df["gfs_tmin_crudo"] = df["tmin_c"]
    df["gfs_tmin_estacion"] = df["tmin_c"] + ajuste
    df["gfs_tmax_estacion"] = df["tmax_c"] + ajuste
    df["amplitud_gfs"] = df["tmax_c"] - df["tmin_c"]
    df["punto_rocio_c"] = punto_rocio(df["tmedia_c"], df["humedad_media_pct"])
    df["diferencia_tmin_rocio"] = df["tmin_c"] - df["punto_rocio_c"]   # la mínima rara vez baja del rocío
    df["despejado_calma"] = (1 - df["nubosidad_noche_pct"] / 100) * np.exp(-df["viento_noche_ms"] / 2)
    df["noche_radiativa"] = ((df["nubosidad_noche_pct"] <= NUBOSIDAD_DESPEJADA_PCT)
                             & (df["viento_noche_ms"] <= VIENTO_CALMA_MS)).astype(float)
    df["dif_altitud_celda_m"] = df["altitud_m"] - df["altitud_celda_m"]
    dia = df["fecha_local"].dt.dayofyear
    df["dia_sin"] = np.sin(2 * np.pi * dia / 365.25)
    df["dia_cos"] = np.cos(2 * np.pi * dia / 365.25)
    df["anio_agricola"] = anio_agricola(df["fecha_local"])
    df["evento_frio"] = (df["observada"] <= EVENTO_FRIO_C).astype(int)

    if len(oni):
        mapa = dict(zip(oni["mes"], oni["oni"]))
        df["oni"] = (df["fecha_local"].dt.to_period("M") - 1).map(mapa).astype(float)
    else:
        df["oni"] = np.nan

    obs = observadas.set_index(["codigo_estacion", "fecha_local"])["tmin_c"]
    claves = pd.MultiIndex.from_arrays(
        [df["codigo_estacion"], df["fecha_local"] - pd.to_timedelta(df["dias"] + 1, unit="D")])
    df["persistencia_tmin"] = obs.reindex(claves).to_numpy()

    previas = observadas[observadas["fecha_local"] < pd.Timestamp(corte)].copy()
    previas["mes"] = previas["fecha_local"].dt.month
    previas["anio_agricola"] = anio_agricola(previas["fecha_local"])
    por_anio = previas.groupby(["codigo_estacion", "mes", "anio_agricola"])["tmin_c"].agg(["sum", "count"])
    total = por_anio.groupby(level=[0, 1]).sum()
    df["mes"] = df["fecha_local"].dt.month
    t = total.reindex(pd.MultiIndex.from_arrays([df["codigo_estacion"], df["mes"]]))
    a = por_anio.reindex(pd.MultiIndex.from_arrays([df["codigo_estacion"], df["mes"], df["anio_agricola"]])).fillna(0)
    n = t["count"].to_numpy() - a["count"].to_numpy()
    s = t["sum"].to_numpy() - a["sum"].to_numpy()
    df["climatologia_tmin"] = np.where(n >= MINIMO_DIAS_CLIMATOLOGIA, s / np.where(n > 0, n, 1), np.nan)

    antes = df[df["fecha_local"] < pd.Timestamp(corte)]
    sesgo = (antes["gfs_tmin_estacion"] - antes["observada"]).groupby([antes["codigo_estacion"], antes["dias"]]).mean()
    df["gfs_altitud_sesgo"] = df["gfs_tmin_estacion"] - sesgo.reindex(
        pd.MultiIndex.from_arrays([df["codigo_estacion"], df["dias"]])).fillna(0).to_numpy()
    return df
