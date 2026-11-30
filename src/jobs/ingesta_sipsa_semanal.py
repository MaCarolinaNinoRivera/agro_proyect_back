import json
import sys
import time
from datetime import date, datetime, timedelta

from sqlalchemy import text
from zeep.helpers import serialize_object

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.market.sipsa_dane_adapter import SipsaDaneAdapter
from src.core.logger import logger
from src.jobs.cargar_sipsa_mensual import normalizar, separar_mercado
from src.jobs.mercados import Canonizador

FUENTE = "SOAP_SEMANA_MADR"
FUENTE_BITACORA = "SIPSA-P semanal (SOAP)"

def normalizar_registros(crudos: list, canon: Canonizador | None = None) -> list[dict]:
    filas = {}
    for r in crudos:
        r = dict(r)
        inicio, producto, mercado = r.get("fechaIni"), r.get("artiNombre"), r.get("fuenNombre")
        try:
            medio = float(r.get("promedioKg")) if r.get("promedioKg") is not None else None
        except (TypeError, ValueError):
            medio = None
        if not (inicio and producto and mercado and medio and medio > 0):
            continue
        inicio = inicio.date() if isinstance(inicio, datetime) else inicio
        producto = " ".join(str(producto).replace("*", " ").split())
        mercado = " ".join(str(mercado).split())
        ciudad, central = separar_mercado(mercado)
        num = lambda v: float(v) if v is not None else None
        fila = {
            "semana_inicio": inicio.isoformat(), "semana_fin": (inicio + timedelta(days=6)).isoformat(),
            "producto": producto, "producto_norm": normalizar(producto), "mercado": mercado,
            "mercado_norm": normalizar(mercado), "ciudad": ciudad, "central": central,
            "precio_minimo": num(r.get("minimoKg")), "precio_maximo": num(r.get("maximoKg")), "precio_medio": medio,
        }
        if canon:
            fila = canon.aplicar(fila)
        filas[(inicio, fila["producto_norm"], fila["mercado_norm"])] = fila
    return list(filas.values())

def guardar(engine, filas: list[dict]) -> dict:
    nuevos = cambiados = 0
    consulta = text("""
        INSERT INTO mercado.precios_semanales_central (semana_inicio, semana_fin, producto, producto_norm, mercado,
            mercado_norm, ciudad, central, precio_minimo, precio_maximo, precio_medio, fuente)
        SELECT x.semana_inicio, x.semana_fin, x.producto, x.producto_norm, x.mercado, x.mercado_norm, x.ciudad,
               x.central, x.precio_minimo, x.precio_maximo, x.precio_medio, :fuente
        FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(semana_inicio DATE, semana_fin DATE, producto TEXT,
            producto_norm TEXT, mercado TEXT, mercado_norm TEXT, ciudad TEXT, central TEXT, precio_minimo NUMERIC,
            precio_maximo NUMERIC, precio_medio NUMERIC)
        ON CONFLICT ON CONSTRAINT precios_semanales_central_unico DO UPDATE SET
            precio_minimo = EXCLUDED.precio_minimo, precio_maximo = EXCLUDED.precio_maximo,
            precio_medio = EXCLUDED.precio_medio, actualizado_en = now()
        WHERE mercado.precios_semanales_central.fuente = EXCLUDED.fuente
          AND mercado.precios_semanales_central.precio_medio IS DISTINCT FROM EXCLUDED.precio_medio
        RETURNING (xmax = 0)
    """)
    with engine.begin() as c:
        for i in range(0, len(filas), 5000):
            for (nuevo,) in c.execute(consulta, {"filas": json.dumps(filas[i:i + 5000]), "fuente": FUENTE}):
                nuevos += nuevo
                cambiados += not nuevo
    return {"insertados": nuevos, "actualizados": cambiados}

def ejecutar_ingesta_semanal(adaptador: SipsaDaneAdapter | None = None, engine=None) -> dict:
    engine = engine or get_engine()
    inicio = time.time()
    try:
        cliente = (adaptador or SipsaDaneAdapter())._obtener_cliente()
        crudos = serialize_object(cliente.service.promediosSipsaSemanaMadr()) or []
        filas = normalizar_registros(crudos, Canonizador(engine))
        if not filas:
            raise ValueError("El servicio no devolvió registros semanales válidos.")
        resultado = guardar(engine, filas)
        semanas = sorted({f["semana_inicio"] for f in filas})
        resumen = {"estado": "OK", "recibidos": len(crudos), "validos": len(filas), "semanas": len(semanas),
                   "desde": semanas[0], "hasta": semanas[-1], **resultado}
        _bitacora(engine, "OK", resumen, time.time() - inicio)
        logger.info("SIPSA semanal: %s precios de %s semanas (%s nuevos, %s actualizados), hasta %s",
                    len(filas), len(semanas), resultado["insertados"], resultado["actualizados"], semanas[-1])
        return resumen
    except Exception as exc:
        _bitacora(engine, "ERROR", {}, time.time() - inicio, str(exc)[:2000])
        logger.error("SIPSA semanal falló: %s", exc)
        return {"estado": "ERROR", "error": str(exc)}

def _bitacora(engine, estado, r, duracion, error=None):
    with engine.begin() as c:
        c.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                registros_validos, insertados, actualizados, fecha_dato_min, fecha_dato_max, error)
            VALUES (:f, :e, now(), :d, :rec, :val, :ins, :act, :desde, :hasta, :error)
        """), {"f": FUENTE_BITACORA, "e": estado, "d": round(duracion, 1), "rec": r.get("recibidos"), "val": r.get("validos"),
               "ins": r.get("insertados"), "act": r.get("actualizados"), "desde": r.get("desde"), "hasta": r.get("hasta"),
               "error": error})

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    r = ejecutar_ingesta_semanal()
    print(r)
    sys.exit(0 if r["estado"] == "OK" else 1)
