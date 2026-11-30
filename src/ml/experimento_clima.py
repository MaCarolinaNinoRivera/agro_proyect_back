"""
Experimento de clima · paso 2: ¿la lluvia y el frío mejoran el pronóstico?

Entrena DOS modelos con exactamente la misma prueba del entrenamiento real (mismos parámetros,
periodos, calibración y métricas): A con las variables actuales y B con las mismas + clima. Los
compara en las series del piloto (papa, cebolla junca, tomate en centrales de Bogotá y Boyacá).
No escribe nada en la base.

    python -m src.ml.experimento_clima
    python -m src.ml.experimento_clima --clima output/clima/clima_diario_zonas.csv --solo-piloto

Para no "ver el futuro", el clima de la semana que empieza el sábado S usa datos HASTA el viernes
S-1 (el día anterior a la semana base).

Se mide sobre todo el pronóstico CRUDO (antes de la regla prudente): la pregunta es si el clima le
da al modelo información que no tenía. El publicado pasa por "sin cambio grande" salvo cambios de más
del 5–8 %, así que un clima que mejora la estimación sin cruzar ese umbral quedaría empatado y el
experimento sería ciego a esas mejoras. El publicado se muestra como referencia.
"""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.ml.comun import CLAVES_SERIE, calibrar_escala, matriz, oficial, tipo as obtener_tipo
from src.ml.entrenar import (HORIZONTES, MINIMO_SEMANAS_SERIE, PARAMETROS_BASE, SEMANAS_PRUEBA,
                             SEMANAS_VALIDACION, _metricas)

# Qué series entran al piloto y de qué zona toman el clima
PILOTO = {
    "altiplano_papa": ("papa parda pastusa", "papa superior", "papa criolla limpia", "papa criolla sucia",
                       "papa sabanera", "papa unica"),
    "tota_cebolla": ("cebolla junca aquitania",),
    "ricaurte_tomate": ("tomate chonto",),
}
CENTRALES_PILOTO = ("bogota", "tunja", "duitama", "sogamoso")   # centrales que abastecen esas zonas

VARIABLES_CLIMA = [
    "lluvia_7", "lluvia_30_anom", "lluvia_90_anom", "dias_lluvia_7",   # lluvia reciente y frente a lo normal
    "tmin_7", "dias_frio_7", "tmin_30_anom",                          # frío y heladas
]
NORMAL_DESDE, NORMAL_HASTA = 1991, 2020   # el periodo de referencia estándar en climatología
UMBRAL_FRIO = 3.0                          # °C de temperatura mínima (a 2 m) que indica riesgo de helada

# Regla de decisión (la acordada antes de ver resultados)
MEJORA_MINIMA = 3.0        # % menos de error que el modelo sin clima…
HORIZONTES_MINIMOS = 2     # …en al menos 2 de los 3 horizontes…
SEMANAS_MINIMAS = 60.0     # …y ganando en al menos el 60 % de las semanas de prueba
MAXIMO_SIN_CLIMA = 20.0    # si a más del 20 % de las semanas del piloto le falta el clima, no se corre


# ----------------------------------------------------------------------------- variables de clima
def variables_semanales(diario: pd.DataFrame) -> pd.DataFrame:
    """De clima diario (zona, fecha, lluvia_mm, tmin) a variables por zona y semana (sábado)."""
    filas = []
    for zona, g in diario.sort_values("fecha").groupby("zona"):
        g = g.set_index("fecha").asfreq("D")
        lluvia, tmin = g.lluvia_mm, g.tmin
        d = pd.DataFrame(index=g.index)
        d["lluvia_7"] = lluvia.rolling(7, min_periods=6).sum()
        d["lluvia_30"] = lluvia.rolling(30, min_periods=27).sum()
        d["lluvia_90"] = lluvia.rolling(90, min_periods=80).sum()
        d["dias_lluvia_7"] = (lluvia > 1.0).astype(float).where(lluvia.notna()).rolling(7, min_periods=6).sum()
        d["tmin_7"] = tmin.rolling(7, min_periods=6).min()
        d["dias_frio_7"] = (tmin < UMBRAL_FRIO).astype(float).where(tmin.notna()).rolling(7, min_periods=6).sum()
        d["tmin_30"] = tmin.rolling(30, min_periods=27).mean()

        # Lo normal para cada día del año (1991–2020), suavizado ±7 días
        ref = d[(d.index.year >= NORMAL_DESDE) & (d.index.year <= NORMAL_HASTA)]
        dia = np.minimum(d.index.dayofyear, 365)
        normal = ref.groupby(np.minimum(ref.index.dayofyear, 365))[["lluvia_30", "lluvia_90", "tmin_30"]].mean()
        normal = pd.concat([normal.iloc[-7:], normal, normal.iloc[:7]]).rolling(15, center=True).mean().iloc[7:-7]
        n = normal.reindex(dia)
        d["lluvia_30_anom"] = np.log((d.lluvia_30.values + 1) / (n.lluvia_30.values + 1))   # >0: más lluvia de lo normal
        d["lluvia_90_anom"] = np.log((d.lluvia_90.values + 1) / (n.lluvia_90.values + 1))
        d["tmin_30_anom"] = d.tmin_30.values - n.tmin_30.values                              # <0: más frío de lo normal

        # Para la semana que empieza el sábado S: los valores del viernes S-1 (sin ver el futuro)
        d = d[d.index.dayofweek == 4]   # viernes
        d.index = d.index + pd.Timedelta(days=1)
        filas.append(d[VARIABLES_CLIMA].assign(zona=zona).rename_axis("semana").reset_index())
    return pd.concat(filas, ignore_index=True)


def zona_de(producto: str, mercado: str):
    if not any(c in (mercado or "") for c in CENTRALES_PILOTO):
        return None
    return next((z for z, ps in PILOTO.items() if producto in ps), None)


def agregar_clima(panel: pd.DataFrame, clima: pd.DataFrame) -> pd.DataFrame:
    """Une el clima de su zona a cada serie del piloto; las demás quedan con clima vacío."""
    panel = panel.copy()
    panel["zona"] = [zona_de(p, m) for p, m in zip(panel["producto"], panel["mercado"])]
    return panel.merge(clima, on=["zona", "semana"], how="left")


# ----------------------------------------------------------------------------- el experimento
def comparar(panel: pd.DataFrame, variables: list, categoricas: list, parametros: dict, base: date) -> dict:
    """Entrena A (sin clima) y B (con clima) por horizonte y los compara en las series del piloto."""
    inicio_prueba = pd.Timestamp(base - timedelta(weeks=SEMANAS_PRUEBA))
    inicio_valid = inicio_prueba - pd.Timedelta(weeks=SEMANAS_VALIDACION)
    categorias = {c: sorted(panel[c].dropna().astype(str).unique().tolist()) for c in categoricas}
    resultado = {}
    for h in HORIZONTES:
        y = f"y_{h}"
        d = panel[panel[y].notna() & panel.r_1.notna() & panel.precio.notna()]
        objetivo = d.semana + pd.Timedelta(weeks=h)
        ent, val = d[objetivo < inicio_valid], d[(d.semana >= inicio_valid) & (objetivo < inicio_prueba)]
        pru = d[(d.semana >= inicio_prueba) & d.zona.notna()]   # se evalúa SOLO en el piloto
        salida = {}
        for nombre, vars_ in (("A_sin_clima", variables), ("B_con_clima", variables + VARIABLES_CLIMA)):
            Xe, Xv, Xp = (matriz(x, vars_, categorias) for x in (ent, val, pru))
            modelo = lgb.train(parametros, lgb.Dataset(Xe, ent[y].values), 2000,
                               valid_sets=[lgb.Dataset(Xv, val[y].values)],
                               callbacks=[lgb.early_stopping(100, verbose=False)])
            it = max(modelo.best_iteration or 100, 30)
            escala = calibrar_escala(val[y].values, modelo.predict(Xv, num_iteration=it), h)
            pred = modelo.predict(Xp, num_iteration=it)
            res = pru[CLAVES_SERIE + ["semana", "zona"]].assign(real=pru[y].values, pred=pred, p10=pred, p90=pred)
            ganancia = dict(zip(modelo.feature_name(), modelo.feature_importance("gain")))
            salida[nombre] = {
                "metricas": _metricas(res, h, "prueba", escala=escala), "escala": escala, "res": res,
                "peso_clima_pct": round(100 * sum(ganancia.get(v, 0) for v in VARIABLES_CLIMA) / (sum(ganancia.values()) or 1), 1),
                "error": np.abs(res.real.values - oficial(pred, h, escala)),   # lo publicado
                "error_crudo": np.abs(res.real.values - pred),                 # antes de la regla prudente
            }
        a, b = salida["A_sin_clima"], salida["B_con_clima"]
        mejora = lambda ea, eb: round((1 - eb.mean() / ea.mean()) * 100, 2) if ea.mean() > 0 else None
        por_semana = pd.DataFrame({"semana": a["res"].semana.values, "a": a["error_crudo"], "b": b["error_crudo"]}).groupby("semana").mean()
        distintas = por_semana[(por_semana.a - por_semana.b).abs() > 1e-9]   # los empates no cuentan
        por_zona = {z: mejora(a["error_crudo"][m], b["error_crudo"][m]) for z in PILOTO for m in [a["res"].zona.values == z] if m.any()}
        resultado[h] = {
            "filas_prueba": len(pru), "series": int(pru.groupby(CLAVES_SERIE).ngroups),
            "mae_a": round(a["error_crudo"].mean() * 100, 2), "mae_b": round(b["error_crudo"].mean() * 100, 2),
            "mae_regla": a["metricas"]["mae_regla_pct"],
            "mejora_b_vs_a": mejora(a["error_crudo"], b["error_crudo"]),
            "mejora_publicado": mejora(a["error"], b["error"]),
            "semanas_que_gana_b": round(100 * float((distintas.b < distintas.a).mean()), 1) if len(distintas) else 0.0,
            "semanas": len(por_semana), "por_zona": por_zona, "peso_clima_pct": b["peso_clima_pct"],
            "acierto_direccion_a": a["metricas"]["acierto_direccion"], "acierto_direccion_b": b["metricas"]["acierto_direccion"],
        }
    return resultado


def decision(resultado: dict) -> tuple[bool, str]:
    buenos = [h for h, r in resultado.items()
              if (r["mejora_b_vs_a"] or 0) >= MEJORA_MINIMA and r["semanas_que_gana_b"] >= SEMANAS_MINIMAS]
    if len(buenos) >= HORIZONTES_MINIMOS:
        return True, f"El clima mejora de forma clara y estable a {', '.join(map(str, buenos))} semanas: vale la pena construir la ingesta."
    return False, (f"El clima no mejora lo suficiente (se pedía ≥{MEJORA_MINIMA} % y ganar ≥{SEMANAS_MINIMAS:.0f} % de las semanas "
                   f"en {HORIZONTES_MINIMOS} horizontes; lo cumple en {len(buenos)}). No vale la pena por ahora.")


def imprimir(resultado: dict) -> None:
    print("\nPronóstico CRUDO (antes de la regla prudente): ¿el clima aporta información?")
    print(f"{'Horizonte':<10}{'Series':>7}{'Error sin clima':>17}{'Error con clima':>17}{'Mejora':>9}{'Gana semanas':>14}{'Peso clima':>12}")
    for h, r in resultado.items():
        print(f"{str(h) + ' sem':<10}{r['series']:>7}{r['mae_a']:>16.2f}%{r['mae_b']:>16.2f}%{(r['mejora_b_vs_a'] or 0):>+8.1f}%"
              f"{r['semanas_que_gana_b']:>13.0f}%{r['peso_clima_pct']:>11.1f}%")
    print("Pronóstico PUBLICADO (lo que vería el campesino): mejora",
          " · ".join(f"{h} sem {(r['mejora_publicado'] or 0):+.1f} %" for h, r in resultado.items()))
    print("\nMejora por zona (con clima frente a sin clima):")
    for h, r in resultado.items():
        print(f"   {h} sem: " + " · ".join(f"{z} {v:+.1f} %" for z, v in r["por_zona"].items()))
    print("\nPara comparar: error de la regla simple (que el precio no cambia):",
          " · ".join(f"{h} sem {r['mae_regla']:.2f} %" for h, r in resultado.items()))
    vale, motivo = decision(resultado)
    print(f"\n{'✅' if vale else '⏸'} {motivo}")

def main() -> int:
    from dotenv import load_dotenv
    from src.ml.repositorio import RepositorioML
    load_dotenv()
    a = argparse.ArgumentParser()
    a.add_argument("--clima", default="output/clima/clima_diario_zonas.csv")
    a.add_argument("--solo-piloto", action="store_true", help="Entrenar solo con las series del piloto (más rápido)")
    args = a.parse_args()
    if not Path(args.clima).is_file():
        print(f"No existe {args.clima}: ejecuta primero scripts/descargar_clima_zonas.py")
        return 1

    t = obtener_tipo("lightgbm_semanal_central")
    repo = RepositorioML()
    base = t.semana_base(repo, date.today())
    panel = t.panel_hasta(repo, base)
    panel = panel[panel.semana.dt.date >= t.inicio_datos]
    con_precio = panel[panel.precio.notna()].groupby(CLAVES_SERIE).semana.nunique()
    panel = panel.set_index(CLAVES_SERIE).loc[con_precio[con_precio >= MINIMO_SEMANAS_SERIE].index].reset_index()

    diario = pd.read_csv(args.clima, parse_dates=["fecha"])
    panel = agregar_clima(panel, variables_semanales(diario))
    piloto = panel[panel.zona.notna()]
    print(f"Semana base {base} · series del piloto: {piloto.groupby(CLAVES_SERIE).ngroups} "
          f"({', '.join(f'{z}: {g.groupby(CLAVES_SERIE).ngroups}' for z, g in piloto.groupby('zona'))})")
    sin_clima = float(piloto[VARIABLES_CLIMA].isna().any(axis=1).mean() * 100)
    print(f"Semanas del piloto sin clima: {sin_clima:.1f} %")
    if sin_clima > MAXIMO_SIN_CLIMA:
        print(f"❌ Más del {MAXIMO_SIN_CLIMA:.0f} % de las semanas del piloto no tiene clima: el resultado no sería válido. "
              "Revisa el archivo de clima (¿algún punto vino vacío?) antes de correr el experimento.")
        return 1
    if args.solo_piloto:
        panel = piloto
    imprimir(comparar(panel, t.variables, t.categoricas, {**PARAMETROS_BASE, **t.parametros}, base))
    return 0


if __name__ == "__main__":
    sys.exit(main())
