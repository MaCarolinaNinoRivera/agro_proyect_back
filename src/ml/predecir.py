import argparse
import sys
from datetime import date, timedelta

from src.core.logger import logger
from src.ml.artefacto import desempaquetar
from src.ml.calibracion import factores_activos
from src.ml.comun import CLAVES_SERIE, aplicar_rango, es_grande, matriz, oficial, pct, tipo as obtener_tipo
from src.ml.explicacion import explicar_seguro, resumen_familias
from src.ml.repositorio import RepositorioML

HORIZONTES = (1, 2, 4)

def _factores_produccion(repo: RepositorioML, tipo: str) -> dict:
    """
    El ajuste del rango medido en producción (ml.calibracion_rangos), por horizonte. Se MULTIPLICA
    por el factor que el modelo trae de su entrenamiento. Si no hay o falla, no se ajusta nada.
    """
    try:
        engine = getattr(repo, "engine", None)
        if engine is None:
            from src.adapters.outbound.database.connection import get_engine
            engine = get_engine()
        return factores_activos(engine, tipo)
    except Exception as exc:
        logger.warning("[%s] No se pudo leer la calibración de rangos; se usan los del modelo: %s", tipo, exc)
        return {}

def ejecutar_prediccion(hoy: date | None = None, repo: RepositorioML | None = None, origen: str = "PROGRAMADA",
                        tipo: str | None = None) -> dict:
    hoy = hoy or date.today()
    repo = repo or RepositorioML()
    t = obtener_tipo(tipo)
    ejecucion = repo.iniciar_ejecucion("PREDICCION", origen, t.nombre)
    try:
        campeon = repo.campeon(t.nombre)
        if not campeon:
            repo.terminar_ejecucion(ejecucion, "OMITIDA", detalle={"motivo": "No hay modelo campeón: entrena uno primero."})
            return {"estado": "OMITIDA", "tipo": t.nombre, "motivo": "No hay modelo campeón"}

        al_dia, motivo = t.datos_al_dia(repo, hoy)
        if not al_dia:
            repo.crear_alarma("DATOS", f"[{t.nombre}] {motivo}", "ALTA", modelo_id=campeon["id"])
            repo.terminar_ejecucion(ejecucion, "OMITIDA", modelo_id=campeon["id"], detalle={"motivo": motivo})
            return {"estado": "OMITIDA", "tipo": t.nombre, "motivo": motivo}

        modelo = desempaquetar(bytes(campeon["artefacto"]), campeon["artefacto_sha256"])
        base = t.semana_base(repo, hoy)
        panel = t.panel_hasta(repo, base)
        actuales = panel[(panel.semana.dt.date == base) & panel.precio.notna() & panel.r_1.notna()]
        if actuales.empty:
            motivo = f"No hay precios de la semana del {base} para pronosticar."
            repo.crear_alarma("DATOS", f"[{t.nombre}] {motivo}", "ALTA", modelo_id=campeon["id"])
            repo.terminar_ejecucion(ejecucion, "OMITIDA", modelo_id=campeon["id"], detalle={"motivo": motivo})
            return {"estado": "OMITIDA", "tipo": t.nombre, "motivo": motivo}

        variables = [v for v in modelo["variables"] if v not in modelo["categorias"]]
        X = matriz(actuales, variables, modelo["categorias"])
        conf = repo.confiabilidad(t.nombre).set_index(CLAVES_SERIE + ["horizonte"]).alertas_activas.to_dict()
        produccion = _factores_produccion(repo, t.nombre)
        if produccion:
            logger.info("[%s] Rango ajustado con lo medido en producción: %s", t.nombre,
                        ", ".join(f"{h} sem ×{f:.2f}" for h, f in sorted(produccion.items())))

        filas, principales = [], {}
        for h in HORIZONTES:
            m = modelo["modelos"][h]
            crudo, p10, p90 = m["medio"].predict(X), m["p10"].predict(X), m["p90"].predict(X)
            escala = float((modelo.get("escalas") or {}).get(str(h), 1.0))
            grandes = es_grande(crudo * escala, h)
            medio = oficial(crudo, h, escala)
            factor = float((modelo.get("rangos") or {}).get(str(h), 1.0)) * produccion.get(h, 1.0)
            inferior, superior = aplicar_rango(p10, p90, factor)
            razones = explicar_seguro(m["medio"], X, crudo, medio)
            principales[str(h)] = resumen_familias(razones)
            for i, r in enumerate(actuales.itertuples()):
                confiable = bool(conf.get((r.ciudad, r.mercado, r.producto, h), False))
                grande = bool(grandes[i])
                filas.append({
                    "modelo_id": campeon["id"], "ejecucion_id": ejecucion, "ciudad": r.ciudad, "mercado": r.mercado,
                    "producto": r.producto, "semana_base": base.isoformat(), "horizonte": h,
                    "semana_objetivo": (base + timedelta(weeks=h)).isoformat(), "precio_base": round(float(r.precio_ref), 2),
                    "cambio_esperado_pct": round(pct(medio[i]), 3),
                    "cambio_crudo_pct": round(pct(crudo[i]), 3),
                    "rango_inferior_pct": round(pct(inferior[i]), 3), "rango_superior_pct": round(pct(superior[i]), 3),
                    "direccion": ("SUBE" if crudo[i] > 0 else "BAJA") if grande else "ESTABLE",
                    "alerta": grande and confiable, "confiable": confiable, "razones": razones[i],
                })
        n = repo.guardar_pronosticos(filas)
        alertas = sum(f["alerta"] for f in filas)
        repo.terminar_ejecucion(ejecucion, "OK", modelo_id=campeon["id"], datos_hasta=base, filas=n,
                                detalle={"series": len(actuales), "alertas": alertas, "version": campeon["version"],
                                         "razon_principal": principales,
                                         "ajuste_rango_produccion": {str(h): f for h, f in produccion.items()}})
        logger.info("[%s] Pronóstico OK: %s series × %s horizontes con el modelo %s (semana base %s), %s alertas",
                    t.nombre, len(actuales), len(HORIZONTES), campeon["version"], base, alertas)
        return {"estado": "OK", "tipo": t.nombre, "series": len(actuales), "pronosticos": n, "alertas": alertas,
                "semana_base": base.isoformat(), "version": campeon["version"]}
    except Exception as exc:
        repo.terminar_ejecucion(ejecucion, "ERROR", error=str(exc)[:2000])
        logger.error("[%s] La predicción falló: %s", t.nombre, exc)
        raise

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    a = argparse.ArgumentParser()
    a.add_argument("--tipo", default=None)
    print(ejecutar_prediccion(origen="MANUAL", tipo=a.parse_args().tipo))
    sys.exit(0)
