from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from src.core.logger import logger
from src.ml.comun import pct
from src.ml.importancia import FAMILIAS

LUGAR = "Qué producto y dónde"
MAXIMO_RAZONES = 3
MINIMO_PUNTOS = 0.2
MINIMO_PARTE = 0.10

def _v(fila: pd.Series, nombre: str) -> Optional[float]:
    """Valor de una variable de la fila, en %, o None si no existe o falta."""
    if nombre not in fila.index:
        return None
    x = fila[nombre]
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(x) else pct(x)

def _texto(familia: str, empuja_arriba: bool, fila: pd.Series) -> str:
    """La situación real (desde el valor de las variables), dicha en palabras sencillas."""
    if familia == "Movimiento reciente":
        v = _v(fila, "r_4") if _v(fila, "r_4") is not None else _v(fila, "r_1")
        if v is None or abs(v) < 2:
            return "El precio casi no se ha movido en el último mes."
        sigue = (v > 0) == empuja_arriba
        return (f"El precio {'subió' if v > 0 else 'bajó'} {abs(v):.0f} % en el último mes"
                f"{', y esos movimientos suelen continuar un tiempo' if sigue else ''}.")
    if familia == "Distancia a lo normal":
        v = _v(fila, "desv_26")
        if v is None or abs(v) < 2:
            return "Hoy el precio está cerca de lo que costó en promedio en los últimos 6 meses."
        if v >= 100:
            cuanto = f"en {'más del doble' if v < 200 else 'más del triple'} de"
        elif v <= -50:
            cuanto = "en menos de la mitad de"
        else:
            cuanto = f"{abs(v):.0f} % {'por encima' if v > 0 else 'por debajo'} de"
        vuelve = (v > 0) != empuja_arriba
        return (f"Hoy el precio está {cuanto} lo que costó en promedio en los últimos 6 meses."
                f"{' Cuando un precio se aleja tanto de lo normal, suele volver hacia él.' if vuelve else ''}")
    if familia == "Temporada":
        return f"En los últimos años, en esta época el precio de este producto suele {'subir' if empuja_arriba else 'bajar'}."
    if familia == "Abastecimiento":
        v = _v(fila, "ab_4s_vs_52s")
        if v is None:
            return "El abastecimiento de la ciudad."
        if abs(v) < 5:
            return "Está llegando una cantidad normal de producto a la ciudad."
        return f"Está llegando {'más' if v > 0 else 'menos'} producto de lo normal a la ciudad ({v:+.0f} %)."
    if familia == "Clima (El Niño / La Niña)":
        oni = fila.get("oni_0")
        try:
            oni = float(oni)
        except (TypeError, ValueError):
            oni = float("nan")
        if np.isnan(oni):
            return "Las condiciones del Pacífico (El Niño / La Niña)."
        if oni >= 0.5:
            return "Hay condiciones de El Niño (más seco en buena parte del país)."
        if oni <= -0.5:
            return "Hay condiciones de La Niña (más lluvioso en buena parte del país)."
        return "El Pacífico está en condiciones normales (ni El Niño ni La Niña)."
    if familia == "Inestabilidad":
        return "Qué tanto se ha movido el precio en las últimas semanas."
    if familia == "Dispersión de precios":
        return "La diferencia entre los precios más altos y más bajos de la semana."
    if familia == "Calendario (festivos)":
        if fila.get("semana_santa") in (1, 1.0, True):
            return "Es Semana Santa."
        return "Los festivos de la semana."
    if familia == "Otras centrales":
        v, brecha = _v(fila, "otras_r1"), _v(fila, "brecha_inusual")
        partes = []
        if v is not None:
            partes.append("En las demás centrales, el precio casi no cambió la semana pasada" if abs(v) < 2 else
                          f"En las demás centrales, el precio {'subió' if v > 0 else 'bajó'} {abs(v):.0f} % la semana pasada")
        if brecha is not None and abs(brecha) >= 5:
            partes.append(f"aquí está {abs(brecha):.0f} % más {'caro' if brecha > 0 else 'barato'} que de costumbre frente a ellas")
        return (", y ".join(partes) + ".") if partes else "Lo que está pasando con este producto en las demás centrales."
    return "Otras señales del mercado."

FUENTES = {
    "Movimiento reciente": "precios del DANE (SIPSA) en esta central",
    "Distancia a lo normal": "precios del DANE (SIPSA) en esta central",
    "Temporada": "historia de precios del DANE (SIPSA) desde 2016",
    "Inestabilidad": "precios del DANE (SIPSA) en esta central",
    "Dispersión de precios": "precios del DANE (SIPSA) en esta central",
    "Otras centrales": "precios del DANE (SIPSA) en las demás centrales",
    "Abastecimiento": "abastecimiento del DANE (SIPSA-A) en la ciudad",
    "Clima (El Niño / La Niña)": "índice ONI de la NOAA (El Niño / La Niña)",
    "Calendario (festivos)": "calendario de festivos de Colombia",
}
CLIMA = "Clima (El Niño / La Niña)"
CLIMA_PESA_POCO = 0.5

def explicar(booster, X: pd.DataFrame, crudo: np.ndarray, publicado: np.ndarray) -> List[Optional[dict]]:
    """
    Una explicación por fila de X.
      booster:   el modelo "medio" (lgb.Booster) que produjo `crudo`
      crudo:     cambio crudo del modelo, en logaritmo (lo que suman las contribuciones)
      publicado: cambio publicado, en logaritmo (0 si es "sin cambio grande")
    """
    contrib = np.asarray(booster.predict(X, pred_contrib=True))
    nombres = booster.feature_name()
    if contrib.shape[1] != len(nombres) + 1:
        raise ValueError(f"Contribuciones con {contrib.shape[1]} columnas para {len(nombres)} variables")
    base, aportes = contrib[:, -1], contrib[:, :-1]

    diferencia = np.abs(contrib.sum(axis=1) - np.asarray(crudo))
    if diferencia.max(initial=0) > 1e-4:
        logger.warning("Las contribuciones SHAP no suman el pronóstico (diferencia máxima %.6f)", diferencia.max())

    familias = sorted({FAMILIAS.get(n, "Otras") for n in nombres})
    indice = {f: [i for i, n in enumerate(nombres) if FAMILIAS.get(n, "Otras") == f] for f in familias}
    por_familia = {f: aportes[:, idx].sum(axis=1) for f, idx in indice.items()}

    resultado: List[Optional[dict]] = []
    for i in range(len(X)):
        fila = X.iloc[i]
        cambio = float(publicado[i]) != 0.0
        if cambio:
            movimiento = float(crudo[i] - base[i])
            factor = pct(publicado[i]) / movimiento if abs(movimiento) > 1e-9 else 0.0
        else:
            factor = 100.0
        aporte = {f: float(v[i]) * factor for f, v in por_familia.items()}

        visibles = {f: a for f, a in aporte.items() if f != LUGAR}
        total_abs = sum(abs(a) for a in visibles.values()) or 1.0
        razones = [
            {"familia": f, "aporte_pct": round(a, 2), "empuja": "SUBE" if a > 0 else "BAJA",
             "texto": _texto(f, a > 0, fila), "fuente": FUENTES.get(f)}
            for f, a in sorted(visibles.items(), key=lambda x: -abs(x[1]))
            if abs(a) >= MINIMO_PUNTOS and abs(a) / total_abs >= MINIMO_PARTE
        ][:MAXIMO_RAZONES]

        clima_aporte = aporte.get(CLIMA)
        clima = None
        if clima_aporte is not None:
            clima = {"texto": _texto(CLIMA, clima_aporte > 0, fila), "aporte_pct": round(clima_aporte, 2),
                     "empuja": "SUBE" if clima_aporte > 0 else "BAJA", "pesa_poco": abs(clima_aporte) < CLIMA_PESA_POCO,
                     "es_razon": any(r["familia"] == CLIMA for r in razones), "fuente": FUENTES[CLIMA]}
        resultado.append({
            "tipo": "cambio" if cambio else "estable",
            "total_pct": round(pct(publicado[i]), 2) if cambio else round(pct(crudo[i]), 2),
            "razones": razones,
            "clima": clima,
            "lugar_pct": round(aporte.get(LUGAR, 0.0), 2),
        })
    return resultado

def explicar_seguro(booster, X: pd.DataFrame, crudo: np.ndarray, publicado: np.ndarray) -> List[Optional[dict]]:
    """Como explicar(), pero si algo falla el pronóstico se guarda igual, sin explicación."""
    try:
        return explicar(booster, X, crudo, publicado)
    except Exception as error:
        logger.warning("No se pudieron calcular las explicaciones de los pronósticos: %s", error)
        return [None] * len(X)

def resumen_familias(explicaciones: List[Optional[dict]]) -> Dict[str, int]:
    """Cuántas veces cada familia fue la razón principal (para el registro de la ejecución)."""
    conteo: Dict[str, int] = {}
    for e in explicaciones:
        if e and e["razones"]:
            f = e["razones"][0]["familia"]
            conteo[f] = conteo.get(f, 0) + 1
    return dict(sorted(conteo.items(), key=lambda x: -x[1]))
