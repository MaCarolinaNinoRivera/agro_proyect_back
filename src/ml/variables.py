import unicodedata
from datetime import date, timedelta

import numpy as np
import pandas as pd

VARIABLES = [
    "r_1", "r_2", "r_4", "r_8",
    "desv_8", "desv_26",
    "anual",
    "vol_8",
    "ab_anual", "ab_4s_vs_52s", "ab_semana",
    "oni_0", "oni_3", "oni_6",
    "festivos", "semana_santa", "diciembre", "sen", "cos",
]
CATEGORICAS = ["producto", "ciudad_clave", "grupo"]
HORIZONTES = (1, 2, 4)

RETRASO_ABASTECIMIENTO_SEMANAS = 4
RETRASO_ONI_DIAS = 40
MINIMO_DIAS_SEMANA = 2

def clave_ciudad(ciudad: str) -> str:
    """'BOGOTÁ, D.C.' y 'Bogotá, D.C.' → 'bogota' (las fuentes escriben distinto)."""
    t = unicodedata.normalize("NFKD", str(ciudad or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t.split(",")[0].split("(")[0].strip()

LIMITE_PICO = np.log(2.5)
SEMANAS_RELLENO = 3

def precio_de_referencia(lp_observado: pd.Series, claves: list) -> pd.Series:
    """
    Logaritmo del precio "de referencia" de cada semana, calculado SOLO con el pasado, para que el
    entrenamiento y la producción vean exactamente lo mismo:
      1. Semanas sin precio: la última semana conocida (hasta 3 semanas). Nunca la siguiente.
      2. Picos: se limitan frente a la mediana de las 4 semanas anteriores.
    lp_observado debe venir ordenado por serie y semana; claves son las columnas (Series) de la serie.
    """
    lp = lp_observado.groupby(claves).ffill(limit=SEMANAS_RELLENO)
    referencia = lp.groupby(claves).transform(lambda s: s.shift(1).rolling(4, min_periods=2).median())
    moderado = referencia + (lp - referencia).clip(-LIMITE_PICO, LIMITE_PICO)
    return moderado.fillna(lp)

def jueves_de(fecha: date) -> date:
    """Jueves que inicia la semana del DANE que contiene la fecha."""
    return fecha - timedelta(days=(fecha.isoweekday() + 3) % 7)

def ultima_semana_completa(hoy: date) -> date:
    """Jueves de la última semana (jueves a miércoles) que ya terminó."""
    return jueves_de(hoy) - timedelta(days=7)

def construir_panel(precios: pd.DataFrame, abastecimiento: pd.DataFrame, oni: pd.Series,
                    grupos: dict, hasta: date, festivos_colombia) -> pd.DataFrame:
    """
    precios:        semana, ciudad, producto, precio (mediana de la semana), dias
    abastecimiento: semana, ciudad, grupo, toneladas
    oni:            Serie indexada por mes (primer día) con el valor del ONI
    grupos:         producto → grupo de abastecimiento
    hasta:          última semana (jueves) que entra; las posteriores se ignoran
    Devuelve una fila por producto × ciudad × semana, con variables y objetivos.
    """
    p = precios.copy()
    p["semana"] = pd.to_datetime(p.semana)
    p = p[p.semana <= pd.Timestamp(hasta)]
    p["ciudad_clave"] = p.ciudad.map(clave_ciudad)
    p.loc[(p.dias < MINIMO_DIAS_SEMANA) | (p.precio <= 0), "precio"] = np.nan

    filas = []
    for (ciudad, producto), g in p.groupby(["ciudad", "producto"]):
        semanas = pd.date_range(g.semana.min(), pd.Timestamp(hasta), freq="7D")
        s = g.set_index("semana")[["precio", "dias", "ciudad_clave"]].reindex(semanas)
        s["ciudad"], s["producto"] = ciudad, producto
        s["ciudad_clave"] = s.ciudad_clave.ffill().bfill()
        filas.append(s.rename_axis("semana").reset_index())
    if not filas:
        return pd.DataFrame()
    p = pd.concat(filas, ignore_index=True).sort_values(["ciudad", "producto", "semana"])
    serie = [p.ciudad, p.producto]

    lp_observado = np.log(p.precio)
    p["lp"] = precio_de_referencia(lp_observado, serie)
    p["precio_ref"] = np.exp(p.lp)

    g = p.groupby(["ciudad", "producto"]).lp
    for k in (1, 2, 4, 8):
        p[f"r_{k}"] = g.diff(k)
    p["desv_8"] = p.lp - g.transform(lambda s: s.rolling(8, min_periods=6).mean())
    p["desv_26"] = p.lp - g.transform(lambda s: s.rolling(26, min_periods=20).mean())
    p["anual"] = g.diff(52)
    p["vol_8"] = g.transform(lambda s: s.diff().rolling(8, min_periods=6).std())

    for h in HORIZONTES:
        p[f"y_{h}"] = lp_observado.groupby(serie).shift(-h) - p.lp

    p["grupo"] = p.producto.map(grupos)
    if len(abastecimiento):
        a = abastecimiento.copy()
        a["semana"] = pd.to_datetime(a.semana)
        a["ciudad_clave"] = a.ciudad.map(clave_ciudad)
        a = a.groupby(["ciudad_clave", "grupo", "semana"]).toneladas.sum().reset_index()
        a.loc[a.toneladas <= 0, "toneladas"] = np.nan
        a = a.sort_values(["ciudad_clave", "grupo", "semana"])
        ga = a.groupby(["ciudad_clave", "grupo"])
        a["lt"] = np.log(a.toneladas)
        a["ab_anual"] = ga.lt.diff(52)
        a["ab_4s_vs_52s"] = np.log(ga.toneladas.transform(
            lambda s: s.rolling(4, min_periods=3).mean() / s.rolling(52, min_periods=40).mean()))
        a["ab_semana"] = ga.lt.diff(1)
        a["semana"] = a.semana + pd.Timedelta(weeks=RETRASO_ABASTECIMIENTO_SEMANAS)
        p = p.merge(a[["ciudad_clave", "grupo", "semana", "ab_anual", "ab_4s_vs_52s", "ab_semana"]],
                    on=["ciudad_clave", "grupo", "semana"], how="left")
    else:
        p["ab_anual"] = p["ab_4s_vs_52s"] = p["ab_semana"] = np.nan

    mes_disponible = (p.semana - pd.Timedelta(days=RETRASO_ONI_DIAS)).dt.to_period("M").dt.to_timestamp()
    for k in (0, 3, 6):
        p[f"oni_{k}"] = (mes_disponible - pd.DateOffset(months=k)).map(oni)

    semanas = pd.Series(p.semana.unique())
    def festivos(s):
        return sum((s + pd.Timedelta(days=i)).date() in festivos_colombia for i in range(7))
    def santa(s):
        return int(any("Santo" in festivos_colombia.get((s + pd.Timedelta(days=i)).date(), "") for i in range(7)))
    cal = pd.DataFrame({"semana": semanas, "festivos": semanas.map(festivos), "semana_santa": semanas.map(santa)})
    sem_anio = cal.semana.dt.isocalendar().week.astype(int)
    cal["sen"], cal["cos"] = np.sin(2 * np.pi * sem_anio / 52.18), np.cos(2 * np.pi * sem_anio / 52.18)
    cal["diciembre"] = (cal.semana.dt.month == 12).astype(int)
    p = p.merge(cal, on="semana", how="left")

    numericas = p.select_dtypes(include="number").columns
    p[numericas] = p[numericas].replace([np.inf, -np.inf], np.nan)
    return p.sort_values(["ciudad", "producto", "semana"]).reset_index(drop=True)

def matriz(panel: pd.DataFrame, categorias: dict) -> pd.DataFrame:
    """
    Variables listas para el modelo. Las categóricas usan EXACTAMENTE las categorías
    vistas al entrenar (guardadas en el artefacto): un producto nuevo queda como
    desconocido, en lugar de recibir por error el código de otro producto.
    """
    X = panel[VARIABLES].astype(float).copy()
    for c in CATEGORICAS:
        X[c] = pd.Categorical(panel[c], categories=categorias[c])
    return X
