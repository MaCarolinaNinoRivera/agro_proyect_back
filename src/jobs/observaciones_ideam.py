import argparse
import sys
from datetime import date, datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.clima.ideam_socrata_adapter import DATASETS, HORA_DE_LOS_DATOS, IdeamSocrataAdapter
from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.observaciones_repository import ObservacionesRepository
from src.adapters.outbound.geo.copernicus_dem_adapter import CopernicusDemAdapter
from src.domain.geo_entities import fragmento_busqueda
from src.application.observaciones_use_case import ObservacionesUseCase, inicio_dia_utc
from src.core.logger import logger

DEPARTAMENTOS_INICIALES = ["BOYAC"]
NOMBRE_CANDADO = "observaciones_ideam"

def _fecha(texto: str) -> date:
    return date.fromisoformat(texto)

def resolver_departamentos(pedidos) -> list:
    """
    Convierte lo que se pidió en fragmentos de búsqueda para el IDEAM.
    "66" → "RISARALDA" (por el DIVIPOLA) · "Quindío" → "QUIND" · nada → los ya cargados.
    """
    repo = ObservacionesRepository()
    if not pedidos:
        cargados = repo.departamentos_cargados()
        return [fragmento_busqueda(d) for d in cargados] or DEPARTAMENTOS_INICIALES
    codigos = [p for p in pedidos if p.isdigit()]
    nombres = repo.nombres_departamentos([c.zfill(2) for c in codigos]) if codigos else {}
    desconocidos = [c for c in codigos if c.zfill(2) not in nombres]
    if desconocidos:
        raise SystemExit(f"Códigos de departamento que no existen en el DIVIPOLA: {desconocidos}")
    return [fragmento_busqueda(nombres[p.zfill(2)]) if p.isdigit() else fragmento_busqueda(p) for p in pedidos]

def _caso() -> ObservacionesUseCase:
    return ObservacionesUseCase(ObservacionesRepository(), IdeamSocrataAdapter(), CopernicusDemAdapter())

def diagnostico(departamentos) -> int:
    fuente = IdeamSocrataAdapter()
    print(f"\nHora asumida para los datos del IDEAM: {HORA_DE_LOS_DATOS} (variable IDEAM_HORA)\n")
    for variable, dataset in DATASETS.items():
        print(f"===== {variable.upper()} · dataset {dataset} =====")
        try:
            meta = fuente.metadatos(variable)
        except Exception as exc:
            print(f"  No se pudo leer el dataset: {exc}\n  → Revisa el identificador (IDEAM_DATASET_{variable.upper()}).\n")
            continue
        print(f"  Nombre:   {meta['nombre']}\n  Licencia: {meta['licencia']}")
        esperadas = ["codigoestacion", "codigosensor", "fechaobservacion", "valorobservado",
                     "nombreestacion", "departamento", "municipio", "latitud", "longitud"]
        for c in esperadas:
            tipo = meta["columnas"].get(c)
            aviso = "" if tipo else "   ← FALTA"
            if c == "valorobservado" and tipo and tipo != "number":
                aviso = "   ← es texto: min/max por hora no funcionarían bien"
            print(f"    {c:18} {tipo or '-':12}{aviso}")

        print("  Sensores en el departamento:")
        for s in fuente.sensores(variable, departamentos)[:8]:
            print(f"    {s.get('codigosensor', ''):8} {s.get('descripcionsensor', '')[:45]:45} "
                  f"{s.get('unidadmedida', ''):8} {int(float(s.get('lecturas', 0))):>12,} lecturas")

        ahora = datetime.now(timezone.utc)
        estaciones = fuente.estaciones(variable, departamentos, ahora - timedelta(days=30), ahora)
        lecturas = sum(e["lecturas"] for e in estaciones)
        print(f"  Estaciones con datos en los últimos 30 días: {len(estaciones)} ({lecturas:,} lecturas)")
        for e in sorted(estaciones, key=lambda x: -x["lecturas"])[:5]:
            print(f"    {e['codigo_estacion']:12} {e['nombre'][:35]:35} {e['municipio_texto'] or '':20} {e['lecturas']:>8,}")

        if variable == "temperatura":
            ciclo = fuente.ciclo_diario(variable, departamentos)
            if ciclo:
                h_min, h_max = min(ciclo, key=ciclo.get), max(ciclo, key=ciclo.get)
                print(f"  Ciclo del día (reloj del dataset): más frío a las {h_min:02d}:00, más caliente a las {h_max:02d}:00")
                if 3 <= h_min <= 7 and 11 <= h_max <= 16:
                    veredicto = "HORA DE COLOMBIA → IDEAM_HORA=local (el valor por defecto)"
                elif 8 <= h_min <= 12 and 16 <= h_max <= 21:
                    veredicto = "UTC → poner IDEAM_HORA=utc en .env"
                else:
                    veredicto = "no concluyente: compárteme esta salida"
                print(f"  Veredicto: {veredicto}")
        print()
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="Observaciones de estaciones del IDEAM.")
    sub = parser.add_subparsers(dest="accion", required=True)
    for nombre in ("diagnostico", "estaciones", "recolectar", "diario", "todo"):
        p = sub.add_parser(nombre)
        p.add_argument("--departamentos", nargs="+", default=None,
                       help="códigos DIVIPOLA (15 66) o nombres; por defecto, los ya cargados")
        if nombre in ("estaciones", "recolectar", "diario", "todo"):
            p.add_argument("--desde", type=_fecha, required=nombre in ("estaciones", "recolectar", "diario"))
            p.add_argument("--hasta", type=_fecha, default=date.today())
    args = parser.parse_args()

    args.departamentos = resolver_departamentos(args.departamentos)
    logger.info("Departamentos: %s", ", ".join(args.departamentos))
    if args.accion == "diagnostico":
        return diagnostico(args.departamentos)

    candado = CandadoProceso(NOMBRE_CANDADO)
    if not candado.adquirir():
        logger.info("Ya hay una recolección del IDEAM corriendo.")
        return 0
    try:
        caso = _caso()
        if args.accion in ("estaciones", "todo"):
            ya_hay = any(caso.repo.codigos_estaciones(v) for v in ("temperatura", "lluvia"))
            if args.accion == "estaciones" or not ya_hay:
                desde_est = args.desde or (date.today() - timedelta(days=60))
            else:
                desde_est = date.today() - timedelta(days=60)
            logger.info("Estaciones: %s", caso.sincronizar_estaciones(
                args.departamentos, inicio_dia_utc(desde_est), inicio_dia_utc(date.today() + timedelta(days=1))))
        if args.accion == "recolectar":
            for variable in ("temperatura", "lluvia"):
                logger.info("Recolección: %s", caso.recolectar(variable, inicio_dia_utc(args.desde),
                                                                 inicio_dia_utc(args.hasta + timedelta(days=1)),
                                                                 args.departamentos))
        if args.accion == "todo":
            desde = inicio_dia_utc(args.desde) if args.desde else None
            for r in caso.recolectar_pendiente(desde_si_vacio=desde):
                logger.info("Recolección: %s", r)
        if args.accion in ("diario", "todo"):
            desde = args.desde or (args.hasta - timedelta(days=10))
            logger.info("Días consolidados: %s", caso.consolidar(desde, args.hasta))
        return 0
    except Exception as exc:
        logger.error("Falló: %s", exc)
        return 1
    finally:
        candado.liberar()

if __name__ == "__main__":
    sys.exit(main())
