import argparse
import sys
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.clima.gfs_herbie_adapter import BUSQUEDA, GfsHerbieAdapter, leer_grib
from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.clima_repository import ClimaRepository
from src.application.pronostico_clima_use_case import PronosticoClimaUseCase, corrida_esperada
from src.core.logger import logger

NOMBRE_CANDADO = "pronostico_gfs"
TUNJA = ("15001", 5.539880, -73.355539)

def _corrida(texto: str) -> datetime:
    corrida = datetime.strptime(texto, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
    if corrida.hour not in (0, 12):
        raise argparse.ArgumentTypeError("Solo se usan las corridas de las 00 y las 12 UTC.")
    return corrida

def _con_candado(funcion) -> int:
    candado = CandadoProceso(NOMBRE_CANDADO)
    if not candado.adquirir():
        logger.info("Ya hay un proceso de pronóstico corriendo. Se omite este.")
        return 0
    try:
        return funcion()
    finally:
        candado.liberar()

def revisar() -> int:
    resultado = PronosticoClimaUseCase(ClimaRepository(), GfsHerbieAdapter()).revisar()
    logger.info("Pronóstico: %s", {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in resultado.items()})
    return 1 if resultado["accion"] == "error" else 0

def procesar(corrida: datetime, conservar: bool) -> int:
    caso = PronosticoClimaUseCase(ClimaRepository(), GfsHerbieAdapter(conservar_grib=conservar))
    resultado = caso.procesar(corrida)
    caso.vigilar(datetime.now(timezone.utc))
    logger.info("Resultado: %s", resultado)
    return 0 if resultado["accion"] == "procesada" else 1

def rellenar(desde: datetime, hasta: datetime, horas: int, tambien_12z: bool) -> int:
    repo = ClimaRepository()
    caso = PronosticoClimaUseCase(repo, GfsHerbieAdapter())
    corridas = []
    actual = desde
    while actual <= hasta:
        corridas.append(actual)
        if tambien_12z:
            corridas.append(actual + timedelta(hours=12))
        actual += timedelta(days=1)
    pendientes = [c for c in corridas if (repo.obtener_ejecucion("gfs", c) or {}).get("estado") != "ok"]
    logger.info("Relleno: %s corridas en el periodo, %s por procesar (%s h cada una).",
                len(corridas), len(pendientes), horas)
    fallidas = 0
    for i, corrida in enumerate(pendientes, start=1):
        resultado = caso.procesar(corrida, horas=horas)
        if resultado["accion"] != "procesada":
            fallidas += 1
        logger.info("[%s/%s] %s UTC: %s", i, len(pendientes), corrida.strftime("%Y-%m-%d %H"),
                    resultado.get("error") or resultado.get("motivo") or f"{resultado.get('dias')} días")
    logger.info("Relleno terminado: %s procesadas, %s con problema.", len(pendientes) - fallidas, fallidas)
    return 0 if not fallidas else 1

def diagnostico(corrida: datetime, paso: int) -> int:
    fuente = GfsHerbieAdapter(conservar_grib=True)
    h = fuente._herbie(corrida, paso)
    if h.grib is None:
        logger.error("GFS %s f%03d no está publicado.", corrida, paso)
        return 1
    print(f"\nArchivo: {h.grib}\nLíneas del índice que se descargan:")
    inventario = h.inventory(BUSQUEDA)
    columna = "search_this" if "search_this" in inventario.columns else inventario.columns[-1]
    for linea in inventario[columna]:
        print("  ", linea)
    print(f"\nLo que se lee (valor en la celda de Tunja, ya en °C, mm, %, m/s o W/m²):")
    for c in leer_grib(fuente._descargar(corrida, paso), [TUNJA]):
        print(f"   {c.variable:10} {c.tipo:8} {c.inicio_h:>3}-{c.fin_h:<3} h   {c.valores['15001']:9.2f}")
    print("\nLo esperado: mínima, máxima, nubosidad y radiación en ventanas que empiezan en múltiplos de 6;"
          "\nla lluvia aparece dos veces (balde de 6 h y total desde la hora 0): se usa solo una.\n")
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="Pronóstico del tiempo con GFS.")
    sub = parser.add_subparsers(dest="accion")
    sub.add_parser("revisar")
    p_proc = sub.add_parser("procesar")
    p_proc.add_argument("--corrida", type=_corrida, required=True, help="AAAA-MM-DDTHH, ej. 2026-11-08T00")
    p_proc.add_argument("--conservar-grib", action="store_true")
    p_rell = sub.add_parser("rellenar")
    p_rell.add_argument("--desde", type=lambda t: _corrida(f"{t}T00"), required=True, help="AAAA-MM-DD")
    p_rell.add_argument("--hasta", type=lambda t: _corrida(f"{t}T00"), required=True, help="AAAA-MM-DD")
    p_rell.add_argument("--horas", type=int, default=78, help="horizonte a procesar (78 = 3 días completos)")
    p_rell.add_argument("--tambien-12z", action="store_true")
    p_diag = sub.add_parser("diagnostico")
    p_diag.add_argument("--corrida", type=_corrida)
    p_diag.add_argument("--paso", type=int, default=9)
    args = parser.parse_args()

    try:
        if args.accion in (None, "revisar"):
            return _con_candado(revisar)
        if args.accion == "rellenar":
            return _con_candado(lambda: rellenar(args.desde, args.hasta, args.horas, args.tambien_12z))
        if args.accion == "procesar":
            return _con_candado(lambda: procesar(args.corrida, args.conservar_grib))
        corrida = args.corrida or corrida_esperada(datetime.now(timezone.utc)) - timedelta(hours=12)
        return diagnostico(corrida, args.paso)
    except Exception as exc:
        logger.error("Falló el pronóstico: %s", exc)
        return 1

if __name__ == "__main__":
    sys.exit(main())
