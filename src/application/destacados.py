import unicodedata
from typing import Optional

import numpy as np
import pandas as pd

GRUPOS_DEL_CAMPO = ("VERDURAS Y HORTALIZAS", "FRUTAS FRESCAS", "TUBERCULOS, RAICES Y PLATANOS", "GRANOS Y CEREALES")
TOP = 5
SEMANAS_COSTUMBRE = 26
MINIMO_SEMANAS = 8
DIAS_SEMANA_ANTERIOR = 14
MINIMO_CAMBIO_PCT = 3.0
COBERTURA_MINIMA = 0.5

def _normalizar_grupo(grupo) -> str:
    """'Tubérculos, raíces y plátanos' → 'TUBERCULOS, RAICES Y PLATANOS' (el DANE no siempre lo escribe igual)."""
    if grupo is None or (isinstance(grupo, float) and np.isnan(grupo)):
        return ""
    texto = unicodedata.normalize("NFKD", str(grupo))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.upper().split())

_GRUPOS = {_normalizar_grupo(g) for g in GRUPOS_DEL_CAMPO}

def _con_grupo(precios: pd.DataFrame) -> pd.DataFrame:
    """Grupo normalizado; si una fila no lo trae, el que ese producto tiene en sus otras filas."""
    p = precios.copy()
    p["grupo"] = p.grupo.map(_normalizar_grupo)
    vacio = p.grupo == ""
    if vacio.any():
        conocido = p[~vacio].groupby("producto_norm").grupo.agg(lambda g: g.mode().iat[0])
        p.loc[vacio, "grupo"] = p.loc[vacio, "producto_norm"].map(conocido).fillna("")
    return p

def _semana_actual(p: pd.DataFrame) -> pd.Timestamp:
    filas = p.groupby("semana_inicio").size()
    completas = filas[filas >= COBERTURA_MINIMA * filas.max()]
    return completas.index.max()

def calcular(precios: pd.DataFrame, minimo_centrales: int) -> dict:
    """
    precios: semana_inicio, mercado_norm, producto_norm, producto, grupo, precio_medio
    (las últimas ~30 semanas, de las centrales del alcance elegido).
    """
    vacio = {"semana": None, "productos": 0, "sube": [], "baja": [], "caro": [], "barato": []}
    if precios.empty:
        return vacio
    p = _con_grupo(precios)
    p = p[p.grupo.isin(_GRUPOS) & (p.precio_medio > 0)]
    if p.empty:
        return vacio
    p["semana_inicio"] = pd.to_datetime(p.semana_inicio)
    semana = _semana_actual(p)

    series = []
    for (_, producto), s in p.groupby(["mercado_norm", "producto_norm"]):
        hoy = s[s.semana_inicio == semana]
        if hoy.empty:
            continue
        precio = float(hoy.precio_medio.mean())
        antes = s[(s.semana_inicio < semana) & (s.semana_inicio >= semana - pd.Timedelta(days=DIAS_SEMANA_ANTERIOR))]
        costumbre = s[(s.semana_inicio < semana) & (s.semana_inicio >= semana - pd.Timedelta(weeks=SEMANAS_COSTUMBRE))]
        series.append({
            "producto_norm": producto, "producto": hoy.producto.iloc[-1], "grupo": hoy.grupo.iloc[-1], "precio": precio,
            "cambio": np.log(precio / antes.sort_values("semana_inicio").precio_medio.iloc[-1]) if len(antes) else np.nan,
            "frente_costumbre": np.log(precio / costumbre.precio_medio.mean()) if len(costumbre) >= MINIMO_SEMANAS else np.nan,
        })
    if not series:
        return {**vacio, "semana": semana.date()}
    s = pd.DataFrame(series)

    def lista(columna: str, mayores: bool) -> list:
        g = s.dropna(subset=[columna]).groupby("producto_norm").agg(
            producto=("producto", "first"), grupo=("grupo", "first"), valor=(columna, "median"),
            precio_kg=("precio", "median"), centrales=(columna, "size"))
        g = g[g.centrales >= minimo_centrales]
        g["pct"] = (np.exp(g.valor) - 1) * 100
        g = g[g.pct >= MINIMO_CAMBIO_PCT] if mayores else g[g.pct <= -MINIMO_CAMBIO_PCT]
        g = g.sort_values("pct", ascending=not mayores).head(TOP)
        return [{"producto": r.producto, "producto_sipsa": i, "grupo": r.grupo, "pct": round(float(r.pct), 1),
                 "precio_kg": round(float(r.precio_kg)), "centrales": int(r.centrales)} for i, r in g.iterrows()]

    return {
        "semana": semana.date(),
        "productos": int(s.producto_norm.nunique()),
        "sube": lista("cambio", True),
        "baja": lista("cambio", False),
        "caro": lista("frente_costumbre", True),
        "barato": lista("frente_costumbre", False),
    }

def describir_alcance(alcance: str, ciudad: Optional[str], central: Optional[str]) -> str:
    if alcance == "central" and central:
        return f"en {central}"
    if alcance == "ciudad" and ciudad:
        return f"en las centrales de {ciudad}"
    return "en todo el país"
