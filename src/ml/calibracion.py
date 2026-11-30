from typing import Dict, Optional

import numpy as np
import pandas as pd

COBERTURA_OBJETIVO = 0.80
COBERTURA_MINIMA = 0.77
SEMANAS_MINIMAS = 4
PRONOSTICOS_MINIMOS = 300
FACTOR_MINIMO, FACTOR_MAXIMO = 0.9, 2.0

CLAVES_PRONOSTICO = ["ciudad", "mercado", "producto", "horizonte", "semana_objetivo"]

def sin_duplicados(hechos: pd.DataFrame) -> pd.DataFrame:
    """Un pronóstico por serie, horizonte y semana: el del modelo más reciente."""
    claves = [c for c in CLAVES_PRONOSTICO if c in hechos]
    if "modelo_id" not in hechos or len(claves) < 2:
        return hechos
    return hechos.sort_values("modelo_id").drop_duplicates(claves, keep="last")

def estiramientos(g: pd.DataFrame) -> pd.Series:
    """Cuánto habría que estirar el rango de cada pronóstico, desde su centro, para que el precio real quedara adentro."""
    centro = (g.rango_inferior_pct + g.rango_superior_pct) / 2
    medio_ancho = (g.rango_superior_pct - g.rango_inferior_pct) / 2
    distancia = (g.cambio_real_pct - centro).abs().to_numpy()
    ancho = medio_ancho.to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(ancho > 0, distancia / ancho, np.where(distancia > 0, np.inf, 0.0))
    return pd.Series(s, index=g.index)

def _cuantil_ponderado(valores: np.ndarray, pesos: np.ndarray, q: float) -> float:
    orden = np.argsort(valores)
    v, w = valores[orden], pesos[orden]
    acumulado = np.cumsum(w) / w.sum()
    return float(v[np.searchsorted(acumulado, q)])

def calibrar_horizonte(g: pd.DataFrame) -> Dict:
    """Factor y coberturas de un horizonte. g: pronósticos evaluados con rango (de varias semanas)."""
    g = g.dropna(subset=["rango_inferior_pct", "rango_superior_pct", "cambio_real_pct"])
    semanas = g.semana_objetivo.nunique()
    resultado = {"n": int(len(g)), "semanas": int(semanas), "cobertura": None, "factor": None,
                 "cobertura_con_factor": None, "activa": False, "motivo": ""}
    if g.empty:
        resultado["motivo"] = "Sin pronósticos evaluados con rango."
        return resultado

    s = estiramientos(g).to_numpy()
    pesos = (1.0 / g.groupby("semana_objetivo").semana_objetivo.transform("size")).to_numpy()
    cobertura = float(np.average(s <= 1, weights=pesos))
    factor = float(np.clip(_cuantil_ponderado(s, pesos, COBERTURA_OBJETIVO), FACTOR_MINIMO, FACTOR_MAXIMO))
    resultado.update(cobertura=round(cobertura, 4), factor=round(factor, 3),
                     cobertura_con_factor=round(float(np.average(s <= factor, weights=pesos)), 4))

    if semanas < SEMANAS_MINIMAS or len(g) < PRONOSTICOS_MINIMOS:
        resultado["motivo"] = (f"Pocos datos: {semanas} semanas y {len(g)} pronósticos "
                               f"(mínimo {SEMANAS_MINIMAS} y {PRONOSTICOS_MINIMOS}). No se aplica todavía.")
    elif cobertura >= COBERTURA_MINIMA:
        resultado["motivo"] = f"La cobertura ({cobertura:.0%}) está bien: no hace falta ajustar."
    else:
        resultado["activa"] = True
        resultado["motivo"] = (f"Cobertura de {cobertura:.0%} en {semanas} semanas: se estira el rango "
                               f"×{factor:.2f} para volver a cerca de {COBERTURA_OBJETIVO:.0%}.")
    return resultado

def calibrar(hechos: pd.DataFrame) -> Dict[int, Dict]:
    """Un resultado por horizonte (1, 2, 4), con los pronósticos evaluados de todas las versiones, sin duplicados."""
    if hechos.empty:
        return {}
    unicos = sin_duplicados(hechos)
    return {int(horizonte): calibrar_horizonte(g) for horizonte, g in unicos.groupby("horizonte")}

def aplicar(inferior_pct: float, superior_pct: float, factor: float) -> tuple:
    """Estira un rango alrededor de su centro."""
    centro, medio = (inferior_pct + superior_pct) / 2, (superior_pct - inferior_pct) / 2
    return centro - medio * factor, centro + medio * factor

DIAS_VIGENCIA_FACTOR = 14

def factores_activos(engine, tipo: str) -> Dict[int, float]:
    """
    El factor de producción vigente de cada horizonte: el de la última calibración, solo si quedó
    activa y tiene menos de 14 días (si la evaluación deja de correr, el ajuste se apaga solo).
    """
    from sqlalchemy import text
    with engine.connect() as c:
        filas = c.execute(text("""
            SELECT DISTINCT ON (horizonte) horizonte, factor, activa, calculado_en
            FROM ml.calibracion_rangos
            WHERE tipo = :tipo
            ORDER BY horizonte, calculado_en DESC;
        """), {"tipo": tipo}).fetchall()
    from datetime import datetime, timedelta, timezone
    limite = datetime.now(timezone.utc) - timedelta(days=DIAS_VIGENCIA_FACTOR)
    return {int(h): float(f) for h, f, activa, cuando in filas if activa and f and cuando >= limite}
