import sys
import time
from collections import defaultdict
from statistics import mean

from src.adapters.outbound.database.precios_mercado_repository import PreciosMercadoRepository
from src.adapters.outbound.market.sipsa_dane_adapter import SipsaDaneAdapter, _normalizar_texto
from src.core.logger import logger

def agrupar_por_dia(registros: list[dict]) -> list[dict]:
    """
    Una fila por (fecha, producto, ciudad). Si el DANE envía varios registros para la
    misma combinación, se promedian: así lo hacía ya el adaptador al calcular el precio.
    """
    grupos: dict[tuple, list[dict]] = defaultdict(list)
    for r in registros:
        ciudad = (r.get("mercado") or "").strip()
        grupos[(r["fecha"], r["producto_norm"], _normalizar_texto(ciudad))].append(r)

    filas = []
    for (fecha, producto_norm, _), grupo in grupos.items():
        primero = grupo[0]
        regs = [g["reg_id"] for g in grupo if g.get("reg_id") is not None]
        publicaciones = [g["fecha_publicacion"] for g in grupo if g.get("fecha_publicacion")]
        filas.append({
            "fecha": fecha,
            "cod_producto": next((g["cod_producto"] for g in grupo if g.get("cod_producto") is not None), None),
            "producto": primero["producto"],
            "producto_norm": producto_norm,
            "ciudad": (primero.get("mercado") or "").strip(),
            "precio": round(mean(g["precio"] for g in grupo), 2),
            "n_registros": len(grupo),
            "reg_id": max(regs) if regs else None,
            "fecha_publicacion": max(publicaciones) if publicaciones else None,
        })
    return filas

def ejecutar_ingesta(
    adaptador: SipsaDaneAdapter | None = None,
    repositorio: PreciosMercadoRepository | None = None,
    ingesta_id: int | None = None,
) -> dict:
    """
    Descarga, agrupa y guarda. Deja constancia en mercado.ingestas, también si falla.
    "ingesta_id" permite continuar una ingesta ya registrada (la crea el servicio manual,
    para poder responder de inmediato con su número).
    """
    adaptador = adaptador or SipsaDaneAdapter()
    repositorio = repositorio or PreciosMercadoRepository()
    ingesta_id = ingesta_id or repositorio.iniciar_ingesta()
    inicio = time.time()

    try:
        registros, operacion = adaptador.descargar_del_servicio()
        filas = agrupar_por_dia(registros)
        resultado = repositorio.guardar_precios(filas, operacion)
        fechas = [f["fecha"] for f in filas]
        resumen = {
            "registros_recibidos": len(registros),
            "registros_validos": len(filas),
            "fecha_dato_min": min(fechas) if fechas else None,
            "fecha_dato_max": max(fechas) if fechas else None,
            **resultado,
        }
        repositorio.terminar_ingesta(ingesta_id, "OK", **resumen)
        logger.info(
            "Ingesta SIPSA OK en %.0f s: %s registros → %s filas (%s nuevas, %s actualizadas), datos del %s al %s",
            time.time() - inicio, resumen["registros_recibidos"], resumen["registros_validos"],
            resumen["insertados"], resumen["actualizados"], resumen["fecha_dato_min"], resumen["fecha_dato_max"],
        )
        return resumen
    except Exception as exc:
        repositorio.terminar_ingesta(ingesta_id, "ERROR", error=str(exc)[:2000])
        logger.error("Ingesta SIPSA falló: %s", exc)
        raise

if __name__ == "__main__":
    try:
        ejecutar_ingesta()
    except Exception:
        sys.exit(1)
