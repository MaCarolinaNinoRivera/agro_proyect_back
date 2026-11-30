import argparse
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.core.logger import logger
from src.ml.artefacto import empaquetar
from src.ml.importancia import calcular as calcular_importancia
from src.ml.comun import (CLAVES_SERIE, MINIMO_ACIERTO_ALERTAS, MINIMO_ACIERTO_GLOBAL, MINIMO_ALERTAS_PARA_JUZGAR,
                          UMBRAL_ESTABLE, UMBRALES_ALERTA, COBERTURA_MAXIMA_PROMOCION, COBERTURA_MINIMA_PROMOCION,
                          aplicar_rango, calibrar_escala, calibrar_rango, es_grande, matriz, metricas_rango, oficial,
                          tipo as obtener_tipo)
from src.ml.metricas import auc_movimientos, clase_anunciada, curva_umbrales, matriz_confusion
from src.ml.predecir import ejecutar_prediccion
from src.ml.repositorio import RepositorioML

HORIZONTES = (1, 2, 4)
SEMANAS_PRUEBA, SEMANAS_VALIDACION = 26, 52
MINIMO_SEMANAS_SERIE = 104
TOLERANCIA_FRENTE_AL_CAMPEON = 0.5
PEOR_HORIZONTE_PERMITIDO = -1.0
ABREVIATURA = {"lightgbm_global": "ciudad", "lightgbm_semanal_central": "central"}
PARAMETROS_BASE = dict(objective="l1", learning_rate=0.03, num_leaves=15, min_data_in_leaf=80,
                       feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=5.0,
                       verbose=-1, seed=0, deterministic=True, force_row_wise=True)

def _metricas(d: pd.DataFrame, h: int, periodo: str, serie: tuple = ("", "", ""), escala: float = 1.0) -> dict:
    y, yhat = d.real.values, d.pred.values
    mae, mae_regla = np.mean(np.abs(y - oficial(yhat, h, escala))), np.mean(np.abs(y))
    mov = np.abs(y) > UMBRAL_ESTABLE
    alerta = es_grande(yhat * escala, h)
    a = lambda x: None if x is None or np.isnan(x) else round(float(x), 2)
    return {
        "horizonte": h, "periodo": periodo, "ciudad": serie[0], "mercado": serie[1], "producto": serie[2], "n": int(len(d)),
        "mae_pct": a(mae * 100), "mae_regla_pct": a(mae_regla * 100),
        "mejora_pct": a((1 - mae / mae_regla) * 100) if mae_regla > 0 else None,
        "acierto_direccion": a(np.mean(np.sign(yhat[mov]) == np.sign(y[mov])) * 100) if mov.any() else None,
        "n_alertas": int(alerta.sum()),
        "acierto_alertas": a(np.mean(np.sign(yhat[alerta]) == np.sign(y[alerta])) * 100) if alerta.any() else None,
        "cobertura_rango": a(np.mean((y >= d.p10.values) & (y <= d.p90.values)) * 100),
    }

def _version_codigo() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None

def ejecutar_entrenamiento(hoy: date | None = None, repo: RepositorioML | None = None, origen: str = "PROGRAMADA",
                           tipo: str | None = None) -> dict:
    hoy = hoy or date.today()
    repo = repo or RepositorioML()
    t = obtener_tipo(tipo)
    parametros = {**PARAMETROS_BASE, **t.parametros}
    ejecucion = repo.iniciar_ejecucion("ENTRENAMIENTO", origen, t.nombre)
    inicio_reloj = time.time()
    try:
        base = t.semana_base(repo, hoy)
        panel = t.panel_hasta(repo, base)
        panel = panel[panel.semana.dt.date >= t.inicio_datos]
        con_precio = panel[panel.precio.notna()].groupby(CLAVES_SERIE).semana.nunique()
        validas = con_precio[con_precio >= MINIMO_SEMANAS_SERIE].index
        panel = panel.set_index(CLAVES_SERIE).loc[validas].reset_index()
        columnas = list(dict.fromkeys(CLAVES_SERIE + ["semana", "precio", "precio_ref"] + t.variables + t.categoricas
                                      + [f"y_{h}" for h in HORIZONTES]))
        panel = panel[columnas]
        flotantes = panel.select_dtypes("float64").columns
        panel[flotantes] = panel[flotantes].astype("float32")
        logger.info("[%s] Datos: %s series, %s filas, hasta %s (%.0f s)", t.nombre, len(validas), len(panel), base,
                    time.time() - inicio_reloj)

        inicio_prueba = pd.Timestamp(base - timedelta(weeks=SEMANAS_PRUEBA))
        inicio_valid = inicio_prueba - pd.Timedelta(weeks=SEMANAS_VALIDACION)
        categorias = {c: sorted(panel[c].dropna().astype(str).unique().tolist()) for c in t.categoricas}

        modelos_finales, metricas, resumen, iteraciones_h, escalas, rangos = {}, [], {}, {}, {}, {}
        for h in HORIZONTES:
            y = f"y_{h}"
            d = panel[panel[y].notna() & panel.r_1.notna() & panel.precio.notna()]
            objetivo = d.semana + pd.Timedelta(weeks=h)
            ent = d[objetivo < inicio_valid]
            val = d[(d.semana >= inicio_valid) & (objetivo < inicio_prueba)]
            pru = d[d.semana >= inicio_prueba]
            if min(len(ent), len(val), len(pru)) < 200:
                raise ValueError(f"Datos insuficientes a {h} semanas: {len(ent)}/{len(val)}/{len(pru)}")
            Xt = matriz(d, t.variables, categorias)
            todo = lgb.Dataset(Xt, d[y].values, params={"verbose": -1}, free_raw_data=False).construct()
            posicion = pd.Series(np.arange(len(d)), index=d.index)
            i_ent, i_val, i_pru = (posicion[x.index].values for x in (ent, val, pru))
            d_ent, d_val = todo.subset(i_ent), todo.subset(i_val)
            Xv, Xp = Xt.iloc[i_val], Xt.iloc[i_pru]
            medio = lgb.train(parametros, d_ent, 2000, valid_sets=[d_val], callbacks=[lgb.early_stopping(100, verbose=False)])
            iteraciones = max(medio.best_iteration or 100, 30)
            iteraciones_h[h] = iteraciones
            escala = calibrar_escala(val[y].values, medio.predict(Xv, num_iteration=iteraciones), h)
            escalas[h] = escala
            cuantiles = {q: lgb.train(dict(parametros, objective="quantile", alpha=a), todo.subset(i_ent), iteraciones)
                         for q, a in (("p10", 0.1), ("p90", 0.9))}

            factor = calibrar_rango(val[y].values, cuantiles["p10"].predict(Xv), cuantiles["p90"].predict(Xv))
            rangos[h] = factor

            p10, p90 = cuantiles["p10"].predict(Xp), cuantiles["p90"].predict(Xp)
            sin_calibrar = float(np.mean((pru[y].values >= np.minimum(p10, p90)) & (pru[y].values <= np.maximum(p10, p90))) * 100)
            inferior, superior = aplicar_rango(p10, p90, factor)
            res = pru[CLAVES_SERIE].assign(real=pru[y].values, pred=medio.predict(Xp, num_iteration=iteraciones),
                                           p10=inferior, p90=superior)
            global_h = _metricas(res, h, "prueba", escala=escala)
            rango_h = metricas_rango(res.real.values, res.p10.values, res.p90.values,
                                     pru["vol_8"].values if "vol_8" in pru else None)
            metricas.append(global_h)
            por_serie = [_metricas(g, h, "prueba", k, escala) for k, g in res.groupby(CLAVES_SERIE)]
            metricas.extend(por_serie)
            mejoras = [m["mejora_pct"] for m in por_serie if m["mejora_pct"] is not None]
            resumen[f"h{h}"] = {k: global_h[k] for k in ("mejora_pct", "acierto_direccion", "n_alertas", "acierto_alertas", "cobertura_rango")}
            real_pct, crudo_pct = (np.exp(res.real.values) - 1) * 100, (np.exp(res.pred.values) - 1) * 100
            resumen[f"h{h}"]["clasificacion"] = {
                "matriz": matriz_confusion(clase_anunciada(crudo_pct, h), real_pct, h),
                "curva": curva_umbrales(crudo_pct, real_pct, h),
                "auc": auc_movimientos(crudo_pct, real_pct, h),
            }
            resumen[f"h{h}"].update(escala=escala, factor_rango=factor, cobertura_sin_calibrar=round(sin_calibrar, 2), rango=rango_h,
                                    mediana_series_pct=round(float(np.median(mejoras)), 2) if mejoras else None,
                                    series_que_pierden=int(sum(m < 0 for m in mejoras)), series=len(mejoras))

            n_final = int(iteraciones * 1.2)
            modelos_finales[h] = {"medio": lgb.train(parametros, todo, n_final)}
            for q, a in (("p10", 0.1), ("p90", 0.9)):
                modelos_finales[h][q] = lgb.train(dict(parametros, objective="quantile", alpha=a), todo, n_final)
            del todo, d_ent, d_val, Xt, Xv, Xp, d, ent, val, pru
            logger.info("[%s] Horizonte %s: mejora %s %% (escala %.2f), alertas %s con %s %% de acierto, rango %.1f %% → %s %% "
                        "(factor %.2f) (%.0f s)", t.nombre, h, global_h["mejora_pct"], escala, global_h["n_alertas"],
                        global_h["acierto_alertas"], sin_calibrar, global_h["cobertura_rango"], factor, time.time() - inicio_reloj)

        umbrales = {str(h): u for h, u in UMBRALES_ALERTA.items()}
        resumen["importancia"] = calcular_importancia(modelos_finales)
        datos, sha = empaquetar(modelos_finales, categorias, t.variables, umbrales, escalas, rangos)
        version = f"{ABREVIATURA.get(t.nombre, t.nombre)}-{hoy.isoformat()}.{datetime.now():%H%M%S}"
        modelo_id = repo.guardar_modelo(
            version=version, tipo=t.nombre, horizontes=list(HORIZONTES), entrenamiento_desde=t.inicio_datos,
            entrenamiento_hasta=base, evaluacion_desde=inicio_prueba.date(), evaluacion_hasta=base,
            n_series=len(validas), n_filas=int(panel.r_1.notna().sum()), variables=t.variables + t.categoricas,
            hiperparametros={**parametros, "iteraciones": iteraciones_h, "escalas": escalas, "rangos": rangos}, umbrales=umbrales,
            version_codigo=_version_codigo(), metricas=resumen, artefacto=datos, sha256=sha, notas=None)
        repo.guardar_metricas(modelo_id, metricas)

        promovido, motivo = _decidir(resumen, repo.campeon(t.nombre, con_artefacto=False))
        if promovido:
            repo.cambiar_estado(modelo_id, "CAMPEON", motivo)
            _confiabilidad_inicial(repo, t.nombre, [m for m in metricas if m["producto"]])
        else:
            repo.cambiar_estado(modelo_id, "RECHAZADO", motivo)
            repo.crear_alarma("ENTRENAMIENTO", f"[{t.nombre}] El modelo {version} no reemplazó al campeón: {motivo}",
                              "BAJA", modelo_id=modelo_id)
        duracion = time.time() - inicio_reloj
        repo.terminar_ejecucion(ejecucion, "OK", modelo_id=modelo_id, datos_hasta=base, filas=int(panel.r_1.notna().sum()),
                                detalle={"version": version, "tipo": t.nombre, "promovido": promovido, "motivo": motivo,
                                         "metricas": resumen, "minutos": round(duracion / 60, 1)})
        logger.info("[%s] Modelo %s %s en %.1f min: %s", t.nombre, version,
                    "PROMOVIDO a campeón" if promovido else "rechazado", duracion / 60, motivo)
        prediccion = ejecutar_prediccion(hoy, repo, origen, t.nombre) if promovido else None
        return {"estado": "OK", "tipo": t.nombre, "version": version, "modelo_id": modelo_id, "promovido": promovido,
                "motivo": motivo, "series": len(validas), "minutos": round(duracion / 60, 1), "metricas": resumen,
                "prediccion": prediccion}
    except Exception as exc:
        repo.terminar_ejecucion(ejecucion, "ERROR", error=str(exc)[:2000])
        logger.error("[%s] El entrenamiento falló: %s", t.nombre, exc)
        raise

def _decidir(resumen: dict, campeon: dict | None) -> tuple[bool, str]:
    mejoras = [resumen[f"h{h}"]["mejora_pct"] or 0 for h in HORIZONTES]
    h2 = resumen["h2"]
    if float(np.mean(mejoras)) < 0:
        return False, f"En promedio se equivoca más que la regla simple ({np.mean(mejoras):.2f} %)"
    if min(mejoras) < PEOR_HORIZONTE_PERMITIDO:
        peor = HORIZONTES[int(np.argmin(mejoras))]
        return False, f"A {peor} semanas pierde {min(mejoras):.2f} % frente a la regla simple (máximo permitido: {PEOR_HORIZONTE_PERMITIDO} %)"
    if h2["n_alertas"] >= 30 and (h2["acierto_alertas"] or 0) < MINIMO_ACIERTO_GLOBAL:
        return False, f"Sus alertas a 2 semanas aciertan solo el {h2['acierto_alertas']} % (mínimo {MINIMO_ACIERTO_GLOBAL:.0f} %)"
    for h in HORIZONTES:
        cobertura = resumen[f"h{h}"].get("cobertura_rango")
        if cobertura is not None and not (COBERTURA_MINIMA_PROMOCION <= cobertura <= COBERTURA_MAXIMA_PROMOCION):
            return False, (f"Su rango a {h} {'semana' if h == 1 else 'semanas'} contiene el precio real el {cobertura} % de las veces "
                           f"(debe estar entre {COBERTURA_MINIMA_PROMOCION:.0f} % y {COBERTURA_MAXIMA_PROMOCION:.0f} %)")
    promedio = float(np.mean(mejoras))
    if campeon:
        previas = [((campeon["metricas"] or {}).get(f"h{h}") or {}).get("mejora_pct") or 0 for h in HORIZONTES]
        if promedio < float(np.mean(previas)) - TOLERANCIA_FRENTE_AL_CAMPEON:
            return False, f"Mejora promedio de {promedio:.1f} %, frente a {np.mean(previas):.1f} % del campeón {campeon['version']}"
        return True, f"Mejora promedio de {promedio:.1f} % (campeón anterior: {np.mean(previas):.1f} %), con datos más recientes"
    return True, f"Primer campeón: mejora promedio de {promedio:.1f} % frente a la regla simple"

def _confiabilidad_inicial(repo: RepositorioML, tipo_modelo: str, por_serie: list[dict]) -> None:
    """Estado inicial de cada serie según la prueba. No pisa lo ya medido en producción."""
    filas = []
    for m in por_serie:
        n, acierto = m["n_alertas"], m["acierto_alertas"]
        if n >= MINIMO_ALERTAS_PARA_JUZGAR and acierto is not None and acierto >= MINIMO_ACIERTO_ALERTAS:
            activa, motivo = True, f"En la prueba, {n} alertas con {acierto:.0f} % de acierto"
        elif n < MINIMO_ALERTAS_PARA_JUZGAR:
            activa, motivo = False, f"Pocas alertas en la prueba ({n}) para saber si acierta"
        else:
            activa, motivo = False, f"En la prueba, sus alertas acertaron solo el {acierto:.0f} %"
        filas.append({"ciudad": m["ciudad"], "mercado": m["mercado"], "producto": m["producto"], "horizonte": m["horizonte"],
                      "alertas_activas": activa, "semanas_evaluadas": m["n"], "n_alertas": n,
                      "acierto_alertas": acierto, "mejora_pct": m["mejora_pct"], "motivo": motivo})
    repo.guardar_confiabilidad(tipo_modelo, filas, sobrescribir=False)

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--tipo", default=None)
    r = ejecutar_entrenamiento(origen="MANUAL", tipo=a.parse_args().tipo)
    for h, m in r["metricas"].items():
        if not h.startswith("h"):
            continue
        c = m.get("clasificacion", {})
        mz = c.get("matriz", {})
        print(f"{h}: mejora {m['mejora_pct']} % · alertas {m['n_alertas']} con {m['acierto_alertas']} % · "
              f"sensibilidad SUBE {(mz.get('por_clase', {}).get('SUBE') or {}).get('sensibilidad')} / "
              f"BAJA {(mz.get('por_clase', {}).get('BAJA') or {}).get('sensibilidad')} · AUC {c.get('auc')}")
        rg = m.get("rango") or {}
        if rg:
            pv = rg.get("cobertura_por_volatilidad") or {}
            print(f"    rango: cubre {m.get('cobertura_rango')} % · ancho {rg.get('ancho_pct')} % · Winkler {rg.get('winkler_pct')}"
                  + (f" · cobertura por volatilidad: baja {pv.get('baja')} % / media {pv.get('media')} % / alta {pv.get('alta')} %" if pv else ""))
    print({k: v for k, v in r.items() if k not in ("prediccion", "metricas")})
    sys.exit(0)
