import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.core.logger import logger
from src.core.settings import get_config
from src.jobs import cargar_boletines_semanales as carga
from src.jobs import descargar_boletines_semanales as descarga

_config = get_config()
CARPETA = Path(get_config().BOLETINES_DIR)
FUENTE = "SIPSA-P boletín semanal (actualización)"
PRIMER_ANIO = 2012

def urls_cargadas(engine) -> set:
    with engine.connect() as c:
        return {u for (u,) in c.execute(text("SELECT url FROM mercado.boletines_semanales WHERE estado = 'CARGADO'"))}

def actualizar_boletines(desde: Optional[int] = None, hasta: Optional[int] = None,
                         carpeta: Optional[Path] = None, engine=None) -> dict:
    hoy = date.today()
    desde, hasta = desde or hoy.year, hasta or hoy.year
    carpeta, engine = Path(carpeta or CARPETA), engine or get_engine()
    inicio = datetime.now()
    try:
        ya = urls_cargadas(engine)
        resumen_descarga = descarga.ejecutar(desde, hasta, carpeta, omitir_urls=ya)
        manifiesto = descarga.leer_manifiesto(carpeta / "manifiesto.csv")
        pendientes = {u for u, f in manifiesto.items() if f.get("estado") == "DESCARGADO" and u not in ya}
        resultados = carga.cargar([str(carpeta)], engine, solo_urls=pendientes) if pendientes else []
        ok = [r for r in resultados if r["estado"] == "OK"]
        resumen = {
            "estado": "OK", "anios": f"{desde}–{hasta}", **resumen_descarga,
            "cargados": len(ok), "con_error": len(resultados) - len(ok),
            "precios_nuevos": sum(r.get("insertados", 0) for r in ok),
            "errores": [{"archivo": r["archivo"], "error": r["error"]} for r in resultados if r["estado"] != "OK"][:20],
            "minutos": round((datetime.now() - inicio).total_seconds() / 60, 1),
        }
        _bitacora(engine, "OK", resumen)
        logger.info("Boletines semanales %s: %s descargados, %s cargados, %s ya estaban en la base",
                    resumen["anios"], resumen["descargados"], resumen["cargados"], resumen["ya_cargados"])
        return resumen
    except Exception as exc:
        _bitacora(engine, "ERROR", {"anios": f"{desde}–{hasta}"}, str(exc)[:2000])
        logger.error("Actualización de boletines semanales falló: %s", exc)
        return {"estado": "ERROR", "anios": f"{desde}–{hasta}", "error": str(exc)}

def cargar_subidos(archivos: list[tuple], engine=None) -> list[dict]:
    """Anexos subidos a mano: las fechas salen del título o del nombre del archivo."""
    engine = engine or get_engine()
    with tempfile.TemporaryDirectory() as tmp:
        rutas = []
        for nombre, contenido in archivos:
            ruta = Path(tmp) / Path(nombre).name
            ruta.write_bytes(contenido)
            rutas.append(str(ruta))
        return carga.cargar(rutas, engine)

def resumen_boletines(engine=None) -> dict:
    engine = engine or get_engine()
    with engine.connect() as c:
        por_anio = [dict(f._mapping) for f in c.execute(text("""
            WITH b AS (
                SELECT anio_pagina AS anio, COUNT(*) FILTER (WHERE estado = 'CARGADO') AS boletines_cargados,
                       COUNT(*) FILTER (WHERE estado = 'ERROR') AS boletines_con_error
                FROM mercado.boletines_semanales GROUP BY 1),
            p AS (
                SELECT EXTRACT(YEAR FROM semana_inicio)::int AS anio, COUNT(DISTINCT semana_inicio) AS semanas,
                       COUNT(DISTINCT producto_norm) AS productos, COUNT(DISTINCT mercado_norm) AS centrales,
                       COUNT(*) AS precios, COUNT(*) FILTER (WHERE fuente = 'SOAP_SEMANA_MADR') AS precios_del_servicio
                FROM mercado.precios_semanales_central GROUP BY 1)
            SELECT COALESCE(p.anio, b.anio) AS anio, p.semanas, p.productos, p.centrales, p.precios,
                   p.precios_del_servicio, b.boletines_cargados, b.boletines_con_error
            FROM p FULL JOIN b ON b.anio = p.anio ORDER BY 1
        """))]
        errores = [dict(f._mapping) for f in c.execute(text("""
            SELECT semana_inicio, semana_fin, archivo, error, actualizado_en FROM mercado.boletines_semanales
            WHERE estado = 'ERROR' ORDER BY semana_inicio DESC LIMIT 50
        """))]
        ultima = c.execute(text("SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central")).scalar()
    return {"ultima_semana": ultima, "por_anio": por_anio, "boletines_con_error": errores}

def ultima_actualizacion_ok(engine=None):
    engine = engine or get_engine()
    with engine.connect() as c:
        return c.execute(text("SELECT MAX(terminada_en) FROM mercado.ingestas WHERE fuente = :f AND estado = 'OK'"),
                         {"f": FUENTE}).scalar()

def _bitacora(engine, estado: str, r: dict, error: Optional[str] = None) -> None:
    with engine.begin() as c:
        c.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                                          registros_validos, insertados, error)
            VALUES (:f, :e, now(), :d, :rec, :val, :ins, :error)
        """), {"f": FUENTE, "e": estado, "d": (r.get("minutos") or 0) * 60, "rec": r.get("encontrados"),
               "val": r.get("cargados"), "ins": r.get("precios_nuevos"), "error": error})

if __name__ == "__main__":
    import argparse, json
    from dotenv import load_dotenv
    load_dotenv()
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--desde", type=int); a.add_argument("--hasta", type=int)
    args = a.parse_args()
    print(json.dumps(actualizar_boletines(args.desde, args.hasta), ensure_ascii=False, indent=2, default=str))
