import argparse
import json
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.core.logger import logger
from src.ml.calibracion import calibrar
from src.ml.comun import (CLAVES_SERIE, MINIMO_ACIERTO_ALERTAS, MINIMO_ALERTAS_PARA_JUZGAR, UMBRALES_ALERTA,
                          tipo as obtener_tipo)
from src.ml.metricas import clase_real, pinball
from src.ml.repositorio import RepositorioML

SEMANAS_VENTANA = 12
SEMANAS_PEOR_QUE_LA_REGLA = 4

def ejecutar_evaluacion(hoy: date | None = None, repo: RepositorioML | None = None, origen: str = "PROGRAMADA",
                        tipo: str | None = None) -> dict:
    hoy = hoy or date.today()
    repo = repo or RepositorioML()
    t = obtener_tipo(tipo)
    ejecucion = repo.iniciar_ejecucion("EVALUACION", origen, t.nombre)
    try:
        base = t.semana_base(repo, hoy)
        pendientes = repo.pronosticos_por_evaluar(base, t.nombre)
        evaluados = 0
        if not pendientes.empty:
            panel = t.panel_hasta(repo, base)
            reales = panel.set_index(CLAVES_SERIE + [panel.semana.dt.date]).precio
            filas = []
            for r in pendientes.itertuples():
                real = reales.get((r.ciudad, r.mercado, r.producto, r.semana_objetivo))
                if real is None or np.isnan(real):
                    continue
                cambio_real = np.log(real / float(r.precio_base))
                esperado = np.log(1 + r.cambio_esperado_pct / 100)
                if r.direccion == "ESTABLE":
                    acierto = abs(cambio_real) < np.log(1 + UMBRALES_ALERTA[int(r.horizonte)])
                else:
                    acierto = np.sign(cambio_real) == np.sign(esperado)
                filas.append({"id": r.id, "precio_real": round(float(real), 2),
                              "cambio_real_pct": round(float((np.exp(cambio_real) - 1) * 100), 3),
                              "error_abs_pct": round(float(abs(cambio_real - esperado) * 100), 3),
                              "acerto_direccion": bool(acierto)})
            repo.guardar_evaluaciones(filas)
            evaluados = len(filas)

        hechos = repo.pronosticos_evaluados(base - timedelta(weeks=SEMANAS_VENTANA + 4), t.nombre)
        _monitoreo(repo, hechos)
        _calibracion(repo, t.nombre, hechos, base)
        apagadas = _confiabilidad(repo, t.nombre, hechos, base)
        alarmas = _alarmas_de_desempeno(repo, t.nombre)
        detalle = {"evaluados": evaluados, "pendientes": int(len(pendientes) - evaluados),
                   "alertas_apagadas": len(apagadas), "alarmas_nuevas": alarmas}
        repo.terminar_ejecucion(ejecucion, "OK", datos_hasta=base, filas=evaluados, detalle=detalle)
        logger.info("[%s] Evaluación OK: %s", t.nombre, detalle)
        return {"estado": "OK", "tipo": t.nombre, **detalle}
    except Exception as exc:
        repo.terminar_ejecucion(ejecucion, "ERROR", error=str(exc)[:2000])
        logger.error("[%s] La evaluación falló: %s", t.nombre, exc)
        raise

def _calibracion(repo: RepositorioML, tipo_modelo: str, hechos: pd.DataFrame, base: date) -> None:
    """
    Cobertura del rango por horizonte del modelo vigente, en las últimas semanas, y el factor que
    la devolvería al 80 %. Se guarda siempre (para verla); solo queda "activa" con evidencia suficiente.
    Un fallo aquí no detiene la evaluación.
    """
    try:
        if hechos.empty or "modelo_id" not in hechos:
            return
        recientes = hechos[hechos.semana_objetivo > base - timedelta(weeks=SEMANAS_VENTANA)]
        if recientes.empty:
            return
        modelo = int(recientes.modelo_id.max())  # referencia: el más reciente; se usan todas las versiones
        resultados = calibrar(recientes)
        engine = getattr(repo, "engine", None)
        if engine is None:
            from src.adapters.outbound.database.connection import get_engine
            engine = get_engine()
        with engine.begin() as c:
            for h, r in resultados.items():
                c.execute(text("""
                    INSERT INTO ml.calibracion_rangos
                        (tipo, modelo_id, horizonte, semanas, n, cobertura, factor, cobertura_con_factor, activa, motivo)
                    VALUES (:tipo, :modelo, :h, :semanas, :n, :cobertura, :factor, :con_factor, :activa, :motivo)
                """), {"tipo": tipo_modelo, "modelo": modelo, "h": h, "semanas": r["semanas"], "n": r["n"],
                       "cobertura": r["cobertura"], "factor": r["factor"], "con_factor": r["cobertura_con_factor"],
                       "activa": r["activa"], "motivo": r["motivo"]})
                logger.info("[%s] Rango a %s semanas: cobertura %s, factor %s. %s", tipo_modelo, h,
                            f"{r['cobertura']:.0%}" if r["cobertura"] is not None else "—", r["factor"], r["motivo"])
    except Exception as exc:
        logger.warning("[%s] No se pudo calcular la calibración de rangos: %s", tipo_modelo, exc)

def _monitoreo(repo: RepositorioML, hechos: pd.DataFrame) -> None:
    if hechos.empty:
        return
    filas = []
    def agregar(g, semana, modelo, h, serie=("", "", "")):
        alertas = g[g.alerta]
        real = clase_real(g.cambio_real_pct.values, int(h))
        grandes = real != "ESTABLE"
        con_rango = g.rango_inferior_pct.notna() & g.rango_superior_pct.notna()
        dentro = con_rango & (g.cambio_real_pct >= g.rango_inferior_pct) & (g.cambio_real_pct <= g.rango_superior_pct)
        filas.append({"semana": semana, "modelo_id": int(modelo), "horizonte": int(h), "ciudad": serie[0],
                      "mercado": serie[1], "producto": serie[2], "n": int(len(g)),
                      "mae_pct": round(float(g.error_abs_pct.mean()), 3), "mae_regla_pct": round(float(g.error_regla_pct.mean()), 3),
                      "n_alertas": int(len(alertas)), "aciertos_alertas": int(alertas.acerto_direccion.sum()),
                      "n_mov_grandes": int(grandes.sum()), "mov_anunciados": int(((g.direccion.values == real) & grandes).sum()),
                      "n_rango": int(con_rango.sum()), "en_rango": int(dentro.sum()),
                      "pinball_pct": pinball(g.cambio_real_pct[con_rango], g.rango_inferior_pct[con_rango], g.rango_superior_pct[con_rango])})
    for (semana, modelo, h), g in hechos.groupby(["semana_objetivo", "modelo_id", "horizonte"]):
        agregar(g, semana, modelo, h)
        for k, gs in g.groupby(CLAVES_SERIE):
            agregar(gs, semana, modelo, h, k)
    repo.guardar_monitoreo(filas)

def _confiabilidad(repo: RepositorioML, tipo_modelo: str, hechos: pd.DataFrame, base: date) -> list:
    if hechos.empty:
        return []
    recientes = hechos[hechos.semana_objetivo > base - timedelta(weeks=SEMANAS_VENTANA)]
    filas = []
    for (c, m, p, h), g in recientes.groupby(CLAVES_SERIE + ["horizonte"]):
        alertas = g[g.alerta]
        n = len(alertas)
        if n < MINIMO_ALERTAS_PARA_JUZGAR:
            continue
        acierto = round(float(alertas.acerto_direccion.mean() * 100), 2)
        activa = acierto >= MINIMO_ACIERTO_ALERTAS
        motivo = (f"Últimas {SEMANAS_VENTANA} semanas: {n} alertas con {acierto:.0f} % de acierto"
                  + ("" if activa else f" (mínimo {MINIMO_ACIERTO_ALERTAS:.0f} %)"))
        filas.append({"ciudad": c, "mercado": m, "producto": p, "horizonte": int(h), "alertas_activas": activa,
                      "semanas_evaluadas": int(len(g)), "n_alertas": n, "acierto_alertas": acierto, "motivo": motivo})
    apagadas = repo.guardar_confiabilidad(tipo_modelo, filas, sobrescribir=True)
    for f in apagadas:
        lugar = f["mercado"] or f["ciudad"]
        repo.crear_alarma("ALERTAS_APAGADAS",
                          f"[{tipo_modelo}] Se apagaron las alertas de {f['producto']} en {lugar} a {f['horizonte']} semanas: {f['motivo']}",
                          "MEDIA", ciudad=f["ciudad"], mercado=f["mercado"], producto=f["producto"], detalle=f)
    return apagadas

def _alarmas_de_desempeno(repo: RepositorioML, tipo_modelo: str) -> int:
    nuevas = 0
    for h in (1, 2, 4):
        m = repo.monitoreo_global(h, SEMANAS_PEOR_QUE_LA_REGLA, tipo_modelo)
        if len(m) == SEMANAS_PEOR_QUE_LA_REGLA and (m.mae > m.regla).all():
            nuevas += repo.crear_alarma(
                "DESEMPENO", f"[{tipo_modelo}] A {h} semanas, el modelo se equivocó más que la regla simple las últimas {SEMANAS_PEOR_QUE_LA_REGLA} semanas",
                "ALTA", detalle={"semanas": m.semana.astype(str).tolist(), "mae": m.mae.tolist(), "regla": m.regla.tolist()})
    return nuevas

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    a = argparse.ArgumentParser()
    a.add_argument("--tipo", default=None)
    print(ejecutar_evaluacion(origen="MANUAL", tipo=a.parse_args().tipo))
    sys.exit(0)
