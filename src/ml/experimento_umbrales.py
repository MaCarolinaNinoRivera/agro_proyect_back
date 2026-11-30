import argparse
import sys
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.ml.comun import CLAVES_SERIE, UMBRALES_ALERTA, calibrar_escala, matriz, tipo as obtener_tipo
from src.ml.entrenar import HORIZONTES, MINIMO_SEMANAS_SERIE, PARAMETROS_BASE, SEMANAS_VALIDACION

SEMANAS_BLOQUE, BLOQUES = 26, 3
ACIERTO_CREIBLE = 60.0
MINIMO_ALERTAS = 15
MINIMO_FILAS = 40
UMBRAL_MINIMO = 0.01
SIN_ALERTAS = np.inf

SUBE_SENSIBILIDAD = 5.0
ACIERTO_MINIMO = 70.0
CAIDA_ACIERTO_MAXIMA = 3.0
EMPEORA_ERROR_MAXIMO = 1.0
HORIZONTES_MINIMOS = 2

def umbral_fijo(h: int) -> float:
    return float(np.log(1 + UMBRALES_ALERTA[h]))

def limite_inferior(aciertos: int, n: int, z: float = 1.96) -> float:
    """Límite inferior de Wilson (95 %), en %: el acierto real probablemente no es menor que esto."""
    if n == 0:
        return 0.0
    p = aciertos / n
    centro = p + z * z / (2 * n)
    margen = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return float((centro - margen) / (1 + z * z / n) * 100)

def elegir_umbrales(val: pd.DataFrame, h: int) -> dict:
    """Para cada producto, el umbral más bajo cuyo acierto en la validación es CREÍBLEMENTE ≥ 60 %."""
    fijo = umbral_fijo(h)
    candidatos = np.log(1 + np.arange(UMBRAL_MINIMO, UMBRALES_ALERTA[h] + 1e-9, 0.005))
    umbrales = {}
    for producto, g in val.groupby("producto"):
        if len(g) < MINIMO_FILAS:
            umbrales[producto] = fijo
            continue
        pred, real = g.pred.values, g.real.values
        elegido = SIN_ALERTAS
        for u in candidatos:
            alerta = np.abs(pred) >= u
            n, ok = int(alerta.sum()), int(np.sum(np.sign(pred[alerta]) == np.sign(real[alerta])))
            if n >= MINIMO_ALERTAS and limite_inferior(ok, n) >= ACIERTO_CREIBLE:
                elegido = float(u)
                break
        umbrales[producto] = elegido
    return umbrales

def medir(pred: np.ndarray, real: np.ndarray, umbral: np.ndarray, h: int, escala: float) -> dict:
    """Las métricas del panel: alertas, su acierto, la sensibilidad y la mejora del error publicado."""
    alerta = np.abs(pred) >= umbral
    publicado = np.where(alerta, pred * escala, 0.0)
    grandes = np.abs(real) >= umbral_fijo(h)
    anunciados = grandes & alerta & (np.sign(pred) == np.sign(real))
    mae, regla = np.mean(np.abs(real - publicado)), np.mean(np.abs(real))
    return {
        "alertas": int(alerta.sum()),
        "acierto": round(float(np.mean(np.sign(pred[alerta]) == np.sign(real[alerta])) * 100), 1) if alerta.any() else None,
        "sensibilidad": round(float(anunciados.sum() / grandes.sum() * 100), 1) if grandes.any() else None,
        "mejora": round(float((1 - mae / regla) * 100), 2) if regla > 0 else None,
    }

def bloque(panel, variables, categorias, parametros, h, inicio_prueba, fin_prueba) -> dict:
    y = f"y_{h}"
    inicio_valid = inicio_prueba - pd.Timedelta(weeks=SEMANAS_VALIDACION)
    d = panel[panel[y].notna() & panel.r_1.notna() & panel.precio.notna()]
    objetivo = d.semana + pd.Timedelta(weeks=h)
    ent = d[objetivo < inicio_valid]
    val = d[(d.semana >= inicio_valid) & (objetivo < inicio_prueba)]
    pru = d[(d.semana >= inicio_prueba) & (d.semana < fin_prueba)]
    Xe, Xv, Xp = (matriz(x, variables, categorias) for x in (ent, val, pru))
    m = lgb.train(parametros, lgb.Dataset(Xe, ent[y].values), 2000, valid_sets=[lgb.Dataset(Xv, val[y].values)],
                  callbacks=[lgb.early_stopping(100, verbose=False)])
    it = max(m.best_iteration or 100, 30)
    pv, pp = m.predict(Xv, num_iteration=it), m.predict(Xp, num_iteration=it)
    escala = calibrar_escala(val[y].values, pv, h)

    umbrales = elegir_umbrales(val.assign(pred=pv, real=val[y].values), h)
    fijo = np.full(len(pru), umbral_fijo(h))
    propio = pru["producto"].map(umbrales).fillna(umbral_fijo(h)).values
    real = pru[y].values
    a, b = medir(pp, real, fijo, h, escala), medir(pp, real, propio, h, escala)

    detalle = []
    for producto, g in pru.assign(pred=pp, real=real, umbral=propio).groupby("producto"):
        ma = medir(g.pred.values, g.real.values, np.full(len(g), umbral_fijo(h)), h, escala)
        mb = medir(g.pred.values, g.real.values, g.umbral.values, h, escala)
        detalle.append({"producto": producto, "umbral_pct": None if umbrales.get(producto, 0) == SIN_ALERTAS
                        else round((np.exp(umbrales.get(producto, umbral_fijo(h))) - 1) * 100, 1),
                        "alertas_a": ma["alertas"], "alertas_b": mb["alertas"], "acierto_b": mb["acierto"],
                        "sens_a": ma["sensibilidad"], "sens_b": mb["sensibilidad"]})
    silenciados = sum(1 for v in umbrales.values() if v == SIN_ALERTAS)
    bajados = sum(1 for v in umbrales.values() if v < umbral_fijo(h))
    return {"A": a, "B": b, "detalle": detalle, "productos_bajados": bajados, "productos_silenciados": silenciados,
            "productos": len(umbrales)}

def experimento(panel, variables, categoricas, parametros, base: date) -> dict:
    categorias = {c: sorted(panel[c].dropna().astype(str).unique().tolist()) for c in categoricas}
    fin = pd.Timestamp(base)
    bloques = [(fin - pd.Timedelta(weeks=SEMANAS_BLOQUE * (k + 1)), fin - pd.Timedelta(weeks=SEMANAS_BLOQUE * k))
               for k in reversed(range(BLOQUES))]
    resultado = {}
    for h in HORIZONTES:
        resultado[h] = []
        for inicio, fin_b in bloques:
            r = bloque(panel, variables, categorias, parametros, h, inicio, fin_b)
            r["ventana"] = f"{inicio.date()} a {(fin_b - pd.Timedelta(days=1)).date()}"
            resultado[h].append(r)
            print(f"   {h} sem · {r['ventana']}: sensibilidad {r['A']['sensibilidad']} → {r['B']['sensibilidad']} % · "
                  f"acierto {r['A']['acierto']} → {r['B']['acierto']} %", flush=True)
    return resultado

def cumple(r: dict) -> bool:
    a, b = r["A"], r["B"]
    if None in (a["sensibilidad"], b["sensibilidad"], b["acierto"], a["mejora"], b["mejora"]):
        return False
    return (b["sensibilidad"] - a["sensibilidad"] >= SUBE_SENSIBILIDAD and b["acierto"] >= ACIERTO_MINIMO
            and (a["acierto"] is None or b["acierto"] >= a["acierto"] - CAIDA_ACIERTO_MAXIMA)
            and b["mejora"] >= a["mejora"] - EMPEORA_ERROR_MAXIMO)

def imprimir(resultado: dict) -> None:
    print(f"\n{'Horizonte':<10}{'Ventana':<26}{'Alertas A→B':>14}{'Acierto A→B':>16}{'Sensibilidad A→B':>20}{'Mejora A→B':>16}  Cumple")
    for h, bs in resultado.items():
        for r in bs:
            a, b = r["A"], r["B"]
            f = lambda x: "—" if x is None else f"{x:.1f}"
            print(f"{str(h) + ' sem':<10}{r['ventana']:<26}{a['alertas']:>6} → {b['alertas']:<6}{f(a['acierto']):>7} → {f(b['acierto']):<6}"
                  f"{f(a['sensibilidad']):>9} → {f(b['sensibilidad']):<8}{f(a['mejora']):>7} → {f(b['mejora']):<6}  {'✓' if cumple(r) else '✗'}")
    ultimo = {h: bs[-1] for h, bs in resultado.items()}
    print("\nProductos con umbral propio (ventana más reciente): "
          + " · ".join(f"{h} sem: {r['productos_bajados']} más bajo, {r['productos_silenciados']} sin alertas, de {r['productos']}"
                       for h, r in ultimo.items()))
    det = pd.DataFrame(ultimo[1]["detalle"]).assign(gana=lambda x: x.sens_b.fillna(0) - x.sens_a.fillna(0))
    print("\nA 1 semana, ventana más reciente — los productos que más ganan:")
    for r in det.sort_values("gana", ascending=False).head(8).itertuples():
        print(f"   {r.producto:<28} umbral {('sin alertas' if pd.isna(r.umbral_pct) else f'{r.umbral_pct:.1f} %'):<12}"
              f" alertas {r.alertas_a}→{r.alertas_b} · acierto {r.acierto_b} % · sensibilidad {r.sens_a} → {r.sens_b} %")
    buenos = [h for h, bs in resultado.items() if all(cumple(r) for r in bs)]
    if len(buenos) >= HORIZONTES_MINIMOS:
        print(f"\n✅ Los umbrales por producto anuncian más movimientos grandes sin perder acierto a {', '.join(map(str, buenos))} "
              f"semanas, en las {BLOQUES} ventanas: vale la pena llevarlos a producción.")
    else:
        print(f"\n⏸ No alcanza: se pedía ganar ≥{SUBE_SENSIBILIDAD:.0f} puntos de sensibilidad con acierto ≥{ACIERTO_MINIMO:.0f} %, "
              f"en las {BLOQUES} ventanas, en {HORIZONTES_MINIMOS} horizontes; lo cumple en {len(buenos)}.")

def main() -> int:
    global ACIERTO_CREIBLE
    from dotenv import load_dotenv
    from src.ml.repositorio import RepositorioML
    load_dotenv()
    a = argparse.ArgumentParser()
    a.add_argument("--muestra", type=float, default=1.0, help="Fracción de los productos a usar (más rápido)")
    a.add_argument("--acierto-creible", type=float, default=ACIERTO_CREIBLE,
                   help="Límite inferior de acierto (%%) que debe lograr el umbral de un producto en la validación")
    args = a.parse_args()
    ACIERTO_CREIBLE = args.acierto_creible
    print(f"Meta para bajar el umbral de un producto: acierto creíble de al menos {ACIERTO_CREIBLE:.0f} %")
    t = obtener_tipo("lightgbm_semanal_central")
    repo = RepositorioML()
    base = t.semana_base(repo, date.today())
    panel = t.panel_hasta(repo, base)
    panel = panel[panel.semana.dt.date >= t.inicio_datos]
    con_precio = panel[panel.precio.notna()].groupby(CLAVES_SERIE).semana.nunique()
    panel = panel.set_index(CLAVES_SERIE).loc[con_precio[con_precio >= MINIMO_SEMANAS_SERIE].index].reset_index()
    if args.muestra < 1:
        productos = pd.Series(panel["producto"].unique()).sample(frac=args.muestra, random_state=0)
        panel = panel[panel["producto"].isin(productos)]
    print(f"Semana base {base} · {panel.groupby(CLAVES_SERIE).ngroups} series · "
          f"entrenando {BLOQUES * len(HORIZONTES)} modelos ({BLOQUES} ventanas × {len(HORIZONTES)} horizontes)…")
    imprimir(experimento(panel, t.variables, t.categoricas, {**PARAMETROS_BASE, **t.parametros}, base))
    return 0

if __name__ == "__main__":
    sys.exit(main())
