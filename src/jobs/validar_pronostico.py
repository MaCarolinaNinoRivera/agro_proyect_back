import argparse
import sys
from datetime import date

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.validacion_repository import ValidacionRepository
from src.application.validacion_pronostico import EVENTOS, VARIANTES, VARIANTES_MODELO
from src.application.validacion_use_case import CRITERIOS, ValidacionUseCase
from src.core.logger import logger

NOMBRES = {
    "gfs_crudo": "GFS sin corregir", "gfs_altitud": "GFS + altitud", "gfs_altitud_sesgo": "GFS + altitud + error local",
    "persistencia": "Igual que la última noche", "climatologia": "Promedio del mes",
}
NOCHES = {0: "Noche que viene (< 24 h)", 1: "Noche siguiente (24–48 h)", 2: "Dos noches después (48–72 h)"}

def imprimir(r: dict) -> None:
    res = r["resultados"]
    print("\n" + "=" * 78 + "\nINFORME DE VALIDACIÓN DEL PRONÓSTICO DE LA MÍNIMA\n" + "=" * 78)
    print(r["resumen"])
    if res["excluidas_por_altitud"]:
        print(f"\n(Fuera de la evaluación por estar sobre 3.600 m: {', '.join(res['excluidas_por_altitud'])})")
    for x in res.get("excluidas_por_ubicacion_dudosa", []):
        print(f"(Excluida por ubicación dudosa: {x})")

    for dias, b in sorted(res["por_anticipacion"].items(), key=lambda x: int(x[0])):
        print(f"\n--- {NOCHES[int(dias)]} · {b['n']:,} comparaciones ---")
        print(f"  {'':30} {'error prom.':>11} {'sesgo':>7} {'rmse':>6}")
        for v in VARIANTES:
            e = b["errores"][v]
            print(f"  {NOMBRES[v]:30} {e['mae']:>9} °C {e['sesgo']:>+6} {e['rmse']:>6}")
        print("  (sesgo positivo: el pronóstico es más caliente que lo medido)")
        for nombre, umbral in EVENTOS.items():
            ev = b["eventos"][nombre]
            etiqueta = "helada (0 °C medido)" if umbral == 0 else f"noches ≤ {umbral:g} °C"
            print(f"  {etiqueta}: {ev['observados']} medidas")
            for v in VARIANTES_MODELO:
                m = ev["mejor"][v]
                if m:
                    print(f"     {NOMBRES[v]:28} avisar si baja de {m['umbral']:>4} °C → anticipa {m['aciertos']}/"
                          f"{m['aciertos'] + m['perdidas']} ({m['pod']:.0%}), {m['falsas']} falsas ({m['far']:.0%})")
                else:
                    mp = ev["mejor_posible"][v]
                    if mp and mp["pod"] is not None and mp["far"] is not None:
                        print(f"     {NOMBRES[v]:28} no cumple. Lo mejor posible: avisar si baja de {mp['umbral']:>4} °C → "
                              f"anticipa {mp['aciertos']}/{mp['aciertos'] + mp['perdidas']} ({mp['pod']:.0%}), "
                              f"{mp['falsas']} falsas ({mp['far']:.0%})")
                    else:
                        print(f"     {NOMBRES[v]:28} no cumple (ningún aviso acierta)")

    d = res["desgloses"]
    print(f"\n--- Desgloses (noche siguiente, error promedio en °C) ---")
    for titulo, clave in (("Temporada", "por_temporada"), ("Altitud de la estación", "por_altitud"),
                          ("Frecuencia de la estación", "por_frecuencia")):
        print(f"  {titulo}:")
        for g, v in d[clave].items():
            print(f"     {g:28} {v['gfs_altitud']['mae']:>5} (con error local: {v['gfs_altitud_sesgo']['mae']})   "
                  f"n={v['gfs_altitud']['n']:,}")
    print("  Estaciones con más error (GFS + altitud):")
    for e in d["por_estacion"][:8]:
        print(f"     {e['nombre'][:34]:34} {e['altitud_m'] or 0:>6.0f} m  error {e['mae']:>5}  sesgo {e['sesgo']:+5}  "
              f"→ con error local {e['mae_con_sesgo']}  (n={e['n']})")
    print("=" * 78 + "\n")

def main() -> int:
    parser = argparse.ArgumentParser(description="Validación del pronóstico contra el IDEAM.")
    sub = parser.add_subparsers(dest="accion", required=True)
    sub.add_parser("asignar")
    p = sub.add_parser("informe")
    p.add_argument("--desde", type=date.fromisoformat, default=date(2023, 12, 1))
    p.add_argument("--hasta", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()

    caso = ValidacionUseCase(ValidacionRepository())
    try:
        if args.accion == "asignar":
            r = caso.asignar_estaciones()
            for k, v in r.items():
                if isinstance(v, list):
                    print(f"{k}:")
                    for x in v:
                        print(f"   · {x}")
                else:
                    print(f"{k}: {v}")
            return 0
        imprimir(caso.informe(args.desde, args.hasta))
        return 0
    except Exception as exc:
        logger.exception("Falló la validación: %s", exc)
        return 1

if __name__ == "__main__":
    sys.exit(main())
