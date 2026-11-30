import numpy as np
import pandas as pd

VARIABLES_CENTRALES = ["otras_r1", "otras_r4", "otras_suben", "bogota_r1", "brecha", "brecha_inusual"]
CLAVES = ["ciudad", "mercado", "producto"]
MINIMO_OTRAS = 2
SUBE = np.log(1.02)
CORABASTOS = "bogota, d.c., corabastos"

def agregar(panel: pd.DataFrame) -> pd.DataFrame:
    """El panel con las seis variables de otras centrales."""
    p = panel.copy()
    p["_lp"] = np.log(p["precio"].where(p["precio"] > 0))
    for v in ("r_1", "r_4"):
        p[f"_{v}"] = p[v].clip(-0.5, 0.5)
    p["_sube"] = (p["_r_1"] > SUBE).astype(float).where(p["_r_1"].notna())
    g = p.groupby(["producto", "semana"])

    def otras(col: str) -> pd.Series:
        """Promedio sin la propia: (suma de todas − la propia) / (cuántas − 1)."""
        suma, n = g[col].transform("sum"), g[col].transform("count")
        propio = p[col].fillna(0)
        cuenta_otras = n - p[col].notna().astype(int)
        return ((suma - propio) / cuenta_otras.replace(0, np.nan)).where(cuenta_otras >= MINIMO_OTRAS)

    p["otras_r1"], p["otras_r4"], p["otras_suben"] = otras("_r_1"), otras("_r_4"), otras("_sube")
    p["brecha"] = p["_lp"] - otras("_lp")
    habitual = p.sort_values("semana").groupby(CLAVES)["brecha"].transform(
        lambda s: s.shift(1).rolling(26, min_periods=8).mean())
    p["brecha_inusual"] = p["brecha"] - habitual
    bogota = p.loc[p["mercado"] == CORABASTOS, ["producto", "semana", "_r_1"]].rename(columns={"_r_1": "bogota_r1"})
    p = p.drop(columns=[c for c in ("bogota_r1",) if c in p]).merge(bogota, on=["producto", "semana"], how="left")
    p.loc[p["mercado"] == CORABASTOS, "bogota_r1"] = np.nan
    return p.drop(columns=["_lp", "_r_1", "_r_4", "_sube"])
