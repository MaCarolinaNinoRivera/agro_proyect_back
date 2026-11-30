from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.ml.variables import RETRASO_ABASTECIMIENTO_SEMANAS, RETRASO_ONI_DIAS, clave_ciudad, precio_de_referencia

from src.ml.variables_centrales import VARIABLES_CENTRALES, agregar as agregar_variables_centrales

VARIABLES_SEMANAL = [
    "r_1", "r_2", "r_4", "r_8",
    "desv_8", "desv_26",
    "anual",
    "vol_8",
    "dispersion", "dispersion_rel",
    "ab_anual", "ab_4s_vs_52s",
    "oni_0", "oni_3", "oni_6",
    "festivos", "semana_santa", "diciembre", "sen", "cos",
    *VARIABLES_CENTRALES,
]
CATEGORICAS_SEMANAL = ["producto", "mercado", "ciudad_clave", "grupo"]
HORIZONTES = (1, 2, 4)
GRUPOS_EXCLUIDOS = ("PRODUCTOS PROCESADOS",)
GRUPO_ABASTECIMIENTO = {"FRUTAS FRESCAS": "FRUTAS", "VERDURAS Y HORTALIZAS": "VERDURAS Y HORTALIZAS",
                        "TUBERCULOS, RAICES Y PLATANOS": "TUBERCULOS, RAICES Y PLATANOS"}

def sabado_de(inicio: pd.Series) -> pd.Series:
    """Primer sábado desde el inicio de la semana publicada (las irregulares empiezan jueves o viernes)."""
    return inicio + pd.to_timedelta((5 - inicio.dt.weekday) % 7, unit="D")

def ultimo_sabado_completo(hoy: date) -> date:
    """Sábado que inicia la última semana (sábado a viernes) que ya terminó."""
    viernes = hoy - timedelta(days=(hoy.weekday() - 4) % 7 or 7)
    return viernes - timedelta(days=6)

def construir_panel_semanal(precios: pd.DataFrame, abastecimiento: pd.DataFrame, oni: pd.Series,
                            hasta: date, festivos_colombia) -> pd.DataFrame:
    """
    precios: semana_inicio, mercado_norm, mercado, ciudad, producto_norm, grupo,
             precio_medio, precio_minimo, precio_maximo  (de mercado.precios_semanales_central)
    Devuelve una fila por central × producto × sábado, con variables y objetivos.
    """
    p = precios.copy()
    p["semana"] = sabado_de(pd.to_datetime(p.semana_inicio))
    p = p[p.semana <= pd.Timestamp(hasta)]
    p = (p.groupby(["mercado_norm", "producto_norm", "semana"], as_index=False)
          .agg(mercado=("mercado", "last"), ciudad=("ciudad", "last"), grupo=("grupo", "last"),
               precio=("precio_medio", "mean"), minimo=("precio_minimo", "mean"), maximo=("precio_maximo", "mean")))

    inicio = p.groupby(["mercado_norm", "producto_norm"]).semana.min().rename("desde").reset_index()
    sabados = pd.DataFrame({"semana": pd.date_range(p.semana.min(), pd.Timestamp(hasta), freq="7D")})
    grilla = inicio.merge(sabados, how="cross")
    grilla = grilla[grilla.semana >= grilla.desde].drop(columns="desde")
    p = grilla.merge(p, on=["mercado_norm", "producto_norm", "semana"], how="left")
    for c in ("mercado", "ciudad", "grupo"):
        p[c] = p.groupby(["mercado_norm", "producto_norm"])[c].transform(lambda s: s.ffill().bfill())
    p = p.sort_values(["mercado_norm", "producto_norm", "semana"]).reset_index(drop=True)
    serie = [p.mercado_norm, p.producto_norm]

    p.loc[p.precio <= 0, "precio"] = np.nan
    lp_observado = np.log(p.precio)
    p["lp"] = precio_de_referencia(lp_observado, serie)
    p["precio_ref"] = np.exp(p.lp)

    g = p.groupby(["mercado_norm", "producto_norm"]).lp
    for k in (1, 2, 4, 8):
        p[f"r_{k}"] = g.diff(k)
    p["desv_8"] = p.lp - g.transform(lambda s: s.rolling(8, min_periods=6).mean())
    p["desv_26"] = p.lp - g.transform(lambda s: s.rolling(26, min_periods=20).mean())
    p["anual"] = g.diff(52)
    p["vol_8"] = p.groupby(serie).r_1.transform(lambda s: s.rolling(8, min_periods=6).std())
    valida = (p.minimo > 0) & (p.maximo >= p.minimo)
    p["dispersion"] = np.where(valida, np.log(p.maximo.where(valida) / p.minimo.where(valida)), np.nan)
    p["dispersion_rel"] = p.dispersion - p.groupby(serie).dispersion.transform(lambda s: s.rolling(26, min_periods=8).mean())

    for h in HORIZONTES:
        p[f"y_{h}"] = lp_observado.groupby(serie).shift(-h) - p.lp

    p["producto"], p["ciudad_clave"] = p.producto_norm, p.ciudad.map(clave_ciudad)
    p["mercado"] = p.mercado_norm
    p["grupo_ab"] = p.grupo.map(GRUPO_ABASTECIMIENTO).fillna("OTROS GRUPOS")
    if len(abastecimiento):
        a = abastecimiento.copy()
        a["semana"] = sabado_de(pd.to_datetime(a.semana))
        a["ciudad_clave"] = a.ciudad.map(clave_ciudad)
        a = a.groupby(["ciudad_clave", "grupo", "semana"]).toneladas.sum().reset_index().sort_values(["ciudad_clave", "grupo", "semana"])
        a.loc[a.toneladas <= 0, "toneladas"] = np.nan
        ga = a.groupby(["ciudad_clave", "grupo"])
        a["ab_anual"] = np.log(a.toneladas) - np.log(ga.toneladas.shift(52))
        a["ab_4s_vs_52s"] = np.log(ga.toneladas.transform(lambda s: s.rolling(4, min_periods=3).mean() / s.rolling(52, min_periods=40).mean()))
        a["semana"] = a.semana + pd.Timedelta(weeks=RETRASO_ABASTECIMIENTO_SEMANAS)
        p = p.merge(a.rename(columns={"grupo": "grupo_ab"})[["ciudad_clave", "grupo_ab", "semana", "ab_anual", "ab_4s_vs_52s"]],
                    on=["ciudad_clave", "grupo_ab", "semana"], how="left")
    else:
        p["ab_anual"] = p["ab_4s_vs_52s"] = np.nan

    mes_disponible = (p.semana - pd.Timedelta(days=RETRASO_ONI_DIAS)).dt.to_period("M").dt.to_timestamp()
    for k in (0, 3, 6):
        p[f"oni_{k}"] = (mes_disponible - pd.DateOffset(months=k)).map(oni)

    semanas = pd.Series(p.semana.unique())
    cal = pd.DataFrame({"semana": semanas,
                        "festivos": semanas.map(lambda s: sum((s + pd.Timedelta(days=i)).date() in festivos_colombia for i in range(7))),
                        "semana_santa": semanas.map(lambda s: int(any("Santo" in festivos_colombia.get((s + pd.Timedelta(days=i)).date(), "") for i in range(7))))})
    sem_anio = cal.semana.dt.isocalendar().week.astype(int)
    cal["sen"], cal["cos"] = np.sin(2 * np.pi * sem_anio / 52.18), np.cos(2 * np.pi * sem_anio / 52.18)
    cal["diciembre"] = (cal.semana.dt.month == 12).astype(int)
    p = p.merge(cal, on="semana", how="left")

    p = agregar_variables_centrales(p)

    numericas = p.select_dtypes(include="number").columns
    p[numericas] = p[numericas].replace([np.inf, -np.inf], np.nan)
    return p.sort_values(["mercado_norm", "producto_norm", "semana"]).reset_index(drop=True)
