import argparse
import statistics
import sys
import warnings
from datetime import date

from dotenv import load_dotenv

load_dotenv()
warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", message=".*did not converge.*")

from src.adapters.outbound.database.validacion_repository import ValidacionRepository
from src.application.validacion_use_case import CRITERIOS
from src.core.logger import logger
from src.ml.helada.datos import cargar_observadas, cargar_oni, cargar_pares
from src.ml.helada.experimento import ejecutar_noche
from src.ml.helada.variables import agregar_variables
from src.ml.helada.ventana import ejecutar_ventana

NOMBRES = {
    "gfs_crudo": "GFS sin corregir", "gfs_altitud": "GFS + altitud", "gfs_altitud_sesgo": "GFS + error local (Fase D)",
    "climatologia": "Promedio del mes", "persistencia": "Igual que la última noche", "ridge": "Ridge",
    "lightgbm": "LightGBM", "lightgbm_sin_noche": "LightGBM sin nubes ni viento",
    "lightgbm_sigmoide": "LightGBM (calib. sigmoide)", "lightgbm_isotonica": "LightGBM (calib. isotónica)",
    "logistica": "Regresión logística", "frecuencia_historica": "Frecuencia histórica",
    "gfs_altitud_min": "Mínima de GFS + altitud en 3 días", "gfs_altitud_sesgo_min": "Mínima de GFS + error local en 3 días",
    "gfs_crudo_min": "Mínima de GFS crudo en 3 días",
}

def _aviso(x, pct=False):
    c, mp = x["cumple"], x["mejor_posible"]
    fmt = (lambda u: f"{u:.0%}") if pct else (lambda u: f"{u:g} °C")
    if c:
        return f"CUMPLE ({fmt(c['umbral'])}): anticipa {c['pod']:.0%}, falsas {c['far']:.0%}"
    if mp and mp["pod"] is not None and mp["far"] is not None:
        return f"no · mejor {fmt(mp['umbral'])}: anticipa {mp['pod']:.0%}, falsas {mp['far']:.0%}"
    return "no"

def _calib(c):
    estado = {True: "sí", False: "NO", None: "sin casos"}[c["calibrada"]]
    bandas = " ".join(f"[{b['banda']} {b['prometido']:.0%}→{b['ocurrido']:.0%} n={b['n']}]" for b in c["bandas"])
    return f"Brier {c['brier']:.4f} ({c['mejora_sobre_frecuencia']:+.0%}) calibrada: {estado}  {bandas}"

def imprimir_noche(r):
    out = [f"\n### NOCHE · prueba {r['corte']} → {r['fin_prueba']} ({r['filas']['comparables']:,} comparables)"]
    b = r["por_anticipacion"].get(CRITERIOS["anticipacion_dias"])
    if not b:
        return "\n".join(out + ["  sin datos para la noche siguiente"])
    ev = b["eventos_medidos"]
    out.append(f"  Noche siguiente: {b['n']:,} noches · ≤3 °C: {ev['3c']} · ≤2 °C: {ev['2c']} · =0 °C: {ev['0c']}")
    for k, e in sorted(b["errores"].items(), key=lambda x: x[1]["mae"]):
        out.append(f"    {NOMBRES[k]:32} {e['mae']:.2f} °C   ≤3: {_aviso(b['avisos_temperatura']['3c'][k])}")
    if b["temporada_seca"]:
        out.append("  Temporada seca: " + " · ".join(f"{NOMBRES[k]} {v['mae']:.2f}" for k, v in b["temporada_seca"].items()))
    for ev_ in ("2c", "0c"):
        out.append(f"  Aviso ≤{ev_[0]} °C con LightGBM: {_aviso(b['avisos_temperatura'][ev_]['lightgbm'])}")
    out.append("  Probabilidad ≤3 °C:")
    for k, c in b["confiabilidad_3c"].items():
        out.append(f"    {NOMBRES[k]:28} {_aviso(b['avisos_probabilidad_3c'][k], True)}")
        out.append(f"      {_calib(c)}")
    out.append("  LightGBM usa: " + " · ".join(f"{x['variable']} {x['porcentaje']:.0f}%" for x in r["importancia_lightgbm"][:6]))
    s = r.get("sin_estacion")
    if s:
        out.append(f"  Sin estación: LightGBM {s['modelo']['mae']:.2f} °C vs GFS + altitud {s['gfs_altitud']['mae']:.2f} °C")
    v = r["veredicto"]
    out.append(f"  VEREDICTO NOCHE: {v['valor'].upper()}" + "".join(f"\n    · {x}" for x in v["razones"]))
    return "\n".join(out)

def imprimir_ventana(r):
    out = [f"\n### VENTANA DE 3 DÍAS · prueba {r['corte']} → {r['fin_prueba']} "
           f"({r['ventanas']['comparables']:,} ventanas; con noche ≤3 °C: {r['eventos']['3c']}, "
           f"{r['frecuencia_base']:.1%} del total)"]
    out.append("  Aviso por temperatura (mínima de los 3 días):")
    for k in sorted(r["avisos_temperatura"]["3c"], key=lambda k: r["errores_minima_3_dias"][k]["mae"]):
        out.append(f"    {NOMBRES[k]:38} error {r['errores_minima_3_dias'][k]['mae']:.2f} °C · "
                   f"{_aviso(r['avisos_temperatura']['3c'][k])}")
    out.append("  Aviso por probabilidad:")
    for k, c in r["confiabilidad_3c"].items():
        out.append(f"    {NOMBRES[k]:28} {_aviso(r['avisos_probabilidad_3c'][k], True)}")
        out.append(f"      {_calib(c)}")
    v = r["veredicto"]
    linea = f"  VEREDICTO VENTANA: {v['valor'].upper()}"
    if v.get("aviso"):
        a = v["aviso"]
        linea += f" con {NOMBRES[a['modelo']]} ({a['tipo']}, umbral {a['umbral']}): anticipa {a['pod']:.0%}, falsas {a['far']:.0%}"
    return "\n".join([*out, linea, *[f"    · {x}" for x in v["razones"]]])

def _mejor_pod(avisos):
    """El mejor aviso del bloque: entre los que cumplen la regla si hay alguno; si no, el mejor posible."""
    cumplen = [x["cumple"] for x in avisos.values() if x["cumple"]]
    if cumplen:
        return max(cumplen, key=lambda c: c["csi"] or 0)
    posibles = [x["mejor_posible"] for x in avisos.values() if x["mejor_posible"] and x["mejor_posible"]["pod"] is not None]
    return max(posibles, key=lambda c: c["csi"] or 0) if posibles else None

def resumen(noches, ventanas) -> str:
    out = ["\n" + "=" * 86, "RESUMEN ENTRE AÑOS DE PRUEBA", "=" * 86]
    for nombre, rs, extraer in (
        ("Noche siguiente", noches, lambda r: (r["por_anticipacion"].get(1, {}).get("avisos_temperatura", {}).get("3c", {}),
                                               r["por_anticipacion"].get(1, {}).get("avisos_probabilidad_3c", {}))),
        ("Ventana de 3 días", ventanas, lambda r: (r["avisos_temperatura"]["3c"], r["avisos_probabilidad_3c"])),
    ):
        filas = []
        for r in rs:
            temp, prob = extraer(r)
            mejor = _mejor_pod({**temp, **prob})
            if mejor:
                filas.append((r["corte"], mejor["pod"], mejor["far"], r["veredicto"]["valor"]))
        if filas:
            pods, fars = [f[1] for f in filas], [f[2] for f in filas]
            out.append(f"{nombre}: mejor aviso por año → " + " · ".join(f"{c}: anticipa {p:.0%}, falsas {f:.0%} ({v})" for c, p, f, v in filas))
            out.append(f"   mediana: anticipa {statistics.median(pods):.0%}, falsas {statistics.median(fars):.0%} "
                       f"(rango {min(pods):.0%}–{max(pods):.0%} / {min(fars):.0%}–{max(fars):.0%})")
            todos = all(v == "pasa" for *_, v in filas)
            out.append(f"   VEREDICTO GLOBAL: {'PASA en todos los años' if todos else 'NO PASA (debe pasar en todos los años de prueba)'}")
    mae = [(r["corte"], r["por_anticipacion"][1]["errores"]) for r in noches if 1 in r["por_anticipacion"]]
    if mae:
        out.append("Error de la mínima (noche siguiente): " + " · ".join(
            f"{c}: LightGBM {e['lightgbm']['mae']:.2f} / sin nubes ni viento {e['lightgbm_sin_noche']['mae']:.2f} / "
            f"Fase D {e['gfs_altitud_sesgo']['mae']:.2f}" for c, e in mae))
    out.append("=" * 86)
    return "\n".join(out)

def main() -> int:
    parser = argparse.ArgumentParser(description="Experimentos de noche fría (Fase E).")
    parser.add_argument("--desde", type=date.fromisoformat, default=date(2023, 12, 1))
    parser.add_argument("--hasta", type=date.fromisoformat, default=date.today())
    parser.add_argument("--cortes", type=date.fromisoformat, nargs="+", default=[date(2024, 12, 1), date(2025, 12, 1)])
    args = parser.parse_args()
    try:
        pares, observadas, oni = cargar_pares(args.desde, args.hasta), cargar_observadas(), cargar_oni()
        repo, noches, ventanas = ValidacionRepository(), [], []
        for corte in args.cortes:
            fin = min(date(corte.year + 1, corte.month, corte.day), args.hasta)
            df = agregar_variables(pares, observadas, oni, corte)
            rn = ejecutar_noche(df, corte, fin)
            rv = ejecutar_ventana(df, corte, fin)
            texto_n, texto_v = imprimir_noche(rn), imprimir_ventana(rv)
            print(texto_n + texto_v, flush=True)
            parametros = {**CRITERIOS, "corte": str(corte)}
            repo.guardar_validacion("helada_noche", args.desde, fin, parametros, rn, rn["veredicto"]["valor"], texto_n)
            repo.guardar_validacion("helada_ventana", args.desde, fin, parametros, rv, rv["veredicto"]["valor"], texto_v)
            noches.append(rn)
            ventanas.append(rv)
        print(resumen(noches, ventanas))
        return 0
    except Exception as exc:
        logger.exception("Falló el experimento: %s", exc)
        return 1

if __name__ == "__main__":
    sys.exit(main())
