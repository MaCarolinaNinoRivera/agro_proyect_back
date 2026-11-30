import argparse
import sys
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.ml.comun import CLAVES_SERIE, calibrar_escala, matriz, oficial, tipo as obtener_tipo
from src.ml.entrenar import HORIZONTES, MINIMO_SEMANAS_SERIE, PARAMETROS_BASE, SEMANAS_VALIDACION

from src.ml.variables_centrales import VARIABLES_CENTRALES

SEMANAS_BLOQUE, BLOQUES = 26, 3
MEJORA_MINIMA, SEMANAS_MINIMAS, HORIZONTES_MINIMOS = 3.0, 60.0, 2

def cobertura_abastecimiento(panel: pd.DataFrame) -> None:
    """¿El abastecimiento le llega de verdad al modelo de centrales?"""
    recientes = panel[panel["semana"] >= panel["semana"].max() - pd.Timedelta(weeks=104)]
    print("\nCobertura del abastecimiento (filas con dato, últimos 2 años):")
    for v in ("ab_anual", "ab_4s_vs_52s"):
        if v in recientes:
            print(f"   {v:<14} {recientes[v].notna().mean() * 100:5.1f} % de las filas")
    if "grupo" in recientes and "ab_4s_vs_52s" in recientes:
        por = recientes.groupby("grupo")["ab_4s_vs_52s"].apply(lambda s: s.notna().mean() * 100).sort_values()
        print("   por grupo:", " · ".join(f"{g} {v:.0f} %" for g, v in por.items()))

def comparar_bloque(panel, variables, categorias, parametros, h, inicio_prueba, fin_prueba) -> dict:
    """A (variables actuales) contra B (+ otras centrales), en un bloque de prueba."""
    y = f"y_{h}"
    inicio_valid = inicio_prueba - pd.Timedelta(weeks=SEMANAS_VALIDACION)
    d = panel[panel[y].notna() & panel.r_1.notna() & panel.precio.notna()]
    objetivo = d.semana + pd.Timedelta(weeks=h)
    ent = d[objetivo < inicio_valid]
    val = d[(d.semana >= inicio_valid) & (objetivo < inicio_prueba)]
    pru = d[(d.semana >= inicio_prueba) & (d.semana < fin_prueba)]
    if min(len(ent), len(val), len(pru)) < 200:
        raise ValueError(f"Datos insuficientes en el bloque {inicio_prueba.date()} a {h} semanas")
    salida = {}
    for nombre, vars_ in (("A", variables), ("B", variables + VARIABLES_CENTRALES)):
        Xe, Xv, Xp = (matriz(x, vars_, categorias) for x in (ent, val, pru))
        m = lgb.train(parametros, lgb.Dataset(Xe, ent[y].values), 2000, valid_sets=[lgb.Dataset(Xv, val[y].values)],
                      callbacks=[lgb.early_stopping(100, verbose=False)])
        it = max(m.best_iteration or 100, 30)
        escala = calibrar_escala(val[y].values, m.predict(Xv, num_iteration=it), h)
        pred = m.predict(Xp, num_iteration=it)
        ganancia = dict(zip(m.feature_name(), m.feature_importance("gain")))
        salida[nombre] = {"crudo": np.abs(pru[y].values - pred), "publicado": np.abs(pru[y].values - oficial(pred, h, escala)),
                          "peso": 100 * sum(ganancia.get(v, 0) for v in VARIABLES_CENTRALES) / (sum(ganancia.values()) or 1)}
    a, b = salida["A"], salida["B"]
    sem = pd.DataFrame({"s": pru.semana.values, "a": a["crudo"], "b": b["crudo"]}).groupby("s").mean()
    distintas = sem[(sem.a - sem.b).abs() > 1e-9]
    mejora = lambda x, z: round((1 - z.mean() / x.mean()) * 100, 2) if x.mean() > 0 else 0.0
    regla = float(np.mean(np.abs(pru[y].values)) * 100)
    return {"mae_a": round(a["crudo"].mean() * 100, 2), "mae_b": round(b["crudo"].mean() * 100, 2), "mae_regla": round(regla, 2),
            "mejora": mejora(a["crudo"], b["crudo"]), "mejora_publicado": mejora(a["publicado"], b["publicado"]),
            "gana": round(100 * float((distintas.b < distintas.a).mean()), 1) if len(distintas) else 0.0,
            "peso": round(b["peso"], 1), "filas": len(pru)}

def experimento(panel, variables, categoricas, parametros, base: date) -> dict:
    categorias = {c: sorted(panel[c].dropna().astype(str).unique().tolist()) for c in categoricas}
    fin = pd.Timestamp(base)
    bloques = [(fin - pd.Timedelta(weeks=SEMANAS_BLOQUE * (k + 1)), fin - pd.Timedelta(weeks=SEMANAS_BLOQUE * k))
               for k in reversed(range(BLOQUES))]
    resultado = {}
    for h in HORIZONTES:
        resultado[h] = []
        for inicio, fin_b in bloques:
            r = comparar_bloque(panel, variables, categorias, parametros, h, inicio, fin_b)
            r["bloque"] = f"{inicio.date()} a {(fin_b - pd.Timedelta(days=1)).date()}"
            resultado[h].append(r)
            print(f"   {h} sem · {r['bloque']}: mejora {r['mejora']:+.1f} % · gana {r['gana']:.0f} % de las semanas", flush=True)
    return resultado

def decision(resultado: dict) -> tuple[bool, str]:
    buenos = [h for h, bs in resultado.items() if all(b["mejora"] >= MEJORA_MINIMA and b["gana"] >= SEMANAS_MINIMAS for b in bs)]
    if len(buenos) >= HORIZONTES_MINIMOS:
        return True, (f"Las variables de otras centrales mejoran de forma clara y estable a {', '.join(map(str, buenos))} "
                      f"semanas, en las {BLOQUES} ventanas: vale la pena llevarlas al modelo.")
    return False, (f"No alcanza: se pedía ≥{MEJORA_MINIMA} % y ganar ≥{SEMANAS_MINIMAS:.0f} % de las semanas, en las "
                   f"{BLOQUES} ventanas, en {HORIZONTES_MINIMOS} horizontes; lo cumple en {len(buenos)}.")

def imprimir(resultado: dict) -> None:
    print(f"\n{'Horizonte':<10}{'Ventana':<26}{'Sin':>8}{'Con':>8}{'Regla':>8}{'Mejora':>9}{'Gana':>7}{'Publicado':>11}{'Peso':>7}")
    for h, bs in resultado.items():
        for b in bs:
            print(f"{str(h) + ' sem':<10}{b['bloque']:<26}{b['mae_a']:>7.2f}%{b['mae_b']:>7.2f}%{b['mae_regla']:>7.2f}%"
                  f"{b['mejora']:>+8.1f}%{b['gana']:>6.0f}%{b['mejora_publicado']:>+10.1f}%{b['peso']:>6.1f}%")
    print("\nSin/Con: error del pronóstico crudo sin y con las variables nuevas · Regla: error de 'el precio no cambia'")
    print("Publicado: mejora del pronóstico que vería el campesino · Peso: cuánto usó el modelo las variables nuevas")
    vale, motivo = decision(resultado)
    print(f"\n{'✅' if vale else '⏸'} {motivo}")

def main() -> int:
    from dotenv import load_dotenv
    from src.ml.repositorio import RepositorioML
    load_dotenv()
    a = argparse.ArgumentParser()
    a.add_argument("--muestra", type=float, default=1.0, help="Fracción de los productos a usar (más rápido; el resultado que cuenta es con 1.0)")
    args = a.parse_args()

    t = obtener_tipo("lightgbm_semanal_central")
    repo = RepositorioML()
    base = t.semana_base(repo, date.today())
    panel = t.panel_hasta(repo, base)
    panel = panel[panel.semana.dt.date >= t.inicio_datos]
    con_precio = panel[panel.precio.notna()].groupby(CLAVES_SERIE).semana.nunique()
    panel = panel.set_index(CLAVES_SERIE).loc[con_precio[con_precio >= MINIMO_SEMANAS_SERIE].index].reset_index()
    cobertura_abastecimiento(panel)

    if args.muestra < 1:
        productos = pd.Series(panel["producto"].unique()).sample(frac=args.muestra, random_state=0)
        panel = panel[panel["producto"].isin(productos)]
    print(f"\nSemana base {base} · {panel.groupby(CLAVES_SERIE).ngroups} series · filas con 'otras centrales': "
          f"{panel['otras_r1'].notna().mean() * 100:.0f} %")
    print(f"Entrenando {2 * BLOQUES * len(HORIZONTES)} modelos (con y sin, {BLOQUES} ventanas, {len(HORIZONTES)} horizontes)…")
    sin_centrales = [v for v in t.variables if v not in VARIABLES_CENTRALES]
    imprimir(experimento(panel, sin_centrales, t.categoricas, {**PARAMETROS_BASE, **t.parametros}, base))
    return 0

if __name__ == "__main__":
    sys.exit(main())
