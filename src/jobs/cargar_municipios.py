import argparse
import csv
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.geo_admin_repository import GeoAdminRepository
from src.adapters.outbound.geo.copernicus_dem_adapter import CopernicusDemAdapter
from src.application.errors import DatosInvalidos
from src.application.municipios_use_cases import CargaMunicipiosUseCase, leer_csv_divipola
from src.core.logger import logger

NOMBRE_CANDADO = "carga_municipios"

def _mostrar(paso: dict) -> None:
    for nombre, datos in paso.items():
        logger.info("  %-9s %s", nombre, json.dumps(datos, ensure_ascii=False, default=str))

def _con_candado(funcion) -> int:
    candado = CandadoProceso(NOMBRE_CANDADO)
    if not candado.adquirir():
        logger.error("Hay una carga de municipios en curso (quizá desde el panel). Intenta en unos minutos.")
        return 1
    try:
        return funcion()
    finally:
        candado.liberar()

def cargar(ruta: Path) -> int:
    try:
        lectura = leer_csv_divipola(ruta.read_bytes())
    except DatosInvalidos as exc:
        logger.error("%s", exc)
        return 1
    for aviso in lectura.advertencias:
        logger.warning(aviso)

    repo = GeoAdminRepository()
    carga_id = repo.crear_carga("csv_divipola", None, ruta.name, len(lectura.filas))
    logger.info("Carga #%s: %s municipios de %s", carga_id, len(lectura.filas), ruta.name)
    resumen = CargaMunicipiosUseCase(repo, CopernicusDemAdapter()).ejecutar(
        carga_id=carga_id, filas=lectura.filas, advertencias=lectura.advertencias, al_avanzar=_mostrar,
    )
    return _cerrar(resumen)

def recalcular(todas: bool) -> int:
    repo = GeoAdminRepository()
    carga_id = repo.crear_carga("recalculo", None, None, None)
    logger.info("Recálculo #%s", carga_id)
    resumen = CargaMunicipiosUseCase(repo, CopernicusDemAdapter()).ejecutar(
        carga_id=carga_id, recalcular_altitud=todas, al_avanzar=_mostrar,
    )
    return _cerrar(resumen)

def importar_equivalencias(ruta: Path) -> int:
    """Pasa a la base las correcciones hechas a mano en el CSV de la versión anterior."""
    caso = CargaMunicipiosUseCase(GeoAdminRepository())
    with ruta.open(encoding="utf-8") as archivo:
        filas = [f for f in csv.DictReader(archivo) if f.get("ciudad_sipsa_id") and f.get("codigo_divipola")]
    for f in filas:
        codigo = f["codigo_divipola"].strip().zfill(5)
        caso.asignar_municipio_a_ciudad(int(f["ciudad_sipsa_id"]), codigo, None, "Importada del CSV de equivalencias")
        logger.info("  ciudad %s → %s", f["ciudad_sipsa_id"], codigo)
    logger.info("%s equivalencias importadas.", len(filas))
    return 0

def _cerrar(resumen: dict) -> int:
    for aviso in resumen["advertencias"]:
        logger.warning("Aviso: %s", aviso)
    logger.info("Terminado: %s", resumen["estado"])
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="Carga de municipios DIVIPOLA.")
    sub = parser.add_subparsers(dest="accion", required=True)
    p_cargar = sub.add_parser("cargar", help="carga el CSV y corre todos los pasos")
    p_cargar.add_argument("--csv", type=Path, required=True)
    p_recalc = sub.add_parser("recalcular", help="altitudes faltantes, cruce, cercanas y usuarios")
    p_recalc.add_argument("--altitud", choices=["faltantes", "todas"], default="faltantes")
    p_equiv = sub.add_parser("importar-equivalencias", help="importa el CSV de correcciones manuales")
    p_equiv.add_argument("--archivo", type=Path, required=True)
    for p in (p_cargar, p_recalc):
        p.add_argument("--dem", help="carpeta local o URL del Copernicus DEM")
    args = parser.parse_args()

    if getattr(args, "dem", None):
        os.environ["COPERNICUS_DEM_URL"] = args.dem

    try:
        if args.accion == "cargar":
            return _con_candado(lambda: cargar(args.csv))
        if args.accion == "recalcular":
            return _con_candado(lambda: recalcular(args.altitud == "todas"))
        return _con_candado(lambda: importar_equivalencias(args.archivo))
    except Exception as exc:
        logger.error("Falló: %s", exc)
        return 1

if __name__ == "__main__":
    sys.exit(main())
