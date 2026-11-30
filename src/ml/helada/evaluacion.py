from __future__ import annotations

from typing import Any, Dict

import numpy as np

from src.application.validacion_use_case import CRITERIOS

UMBRALES_TEMPERATURA = np.round(np.arange(-2, 8.01, 0.5), 1)
UMBRALES_PROBABILIDAD = np.round(np.concatenate([np.arange(0.02, 0.1, 0.02), np.arange(0.1, 0.96, 0.05)]), 2)

BANDAS_CONFIABILIDAD = [(0.0, 0.05), (0.05, 0.10), (0.10, 0.20), (0.20, 0.40), (0.40, 1.01)]
MINIMO_CASOS_BANDA = 30
TOLERANCIA_BANDA = 0.10

def errores(pred: np.ndarray, obs: np.ndarray) -> Dict[str, float]:
    e = pred - obs
    return {"n": int(len(e)), "mae": round(float(np.mean(np.abs(e))), 3),
            "sesgo": round(float(np.mean(e)), 3), "rmse": round(float(np.sqrt(np.mean(e ** 2))), 3)}

def tabla(aviso: np.ndarray, evento: np.ndarray) -> Dict[str, Any]:
    a, p, f = int(np.sum(aviso & evento)), int(np.sum(~aviso & evento)), int(np.sum(aviso & ~evento))
    return {"aciertos": a, "perdidas": p, "falsas": f,
            "pod": round(a / (a + p), 3) if a + p else None,
            "far": round(f / (a + f), 3) if a + f else None,
            "csi": round(a / (a + p + f), 3) if a + p + f else None}

def mejor_umbral(valores: np.ndarray, evento: np.ndarray, umbrales, avisar_si_menor: bool) -> Dict[str, Any]:
    """El umbral que cumple la regla con más aciertos (CSI) y, aunque ninguno cumpla, el mejor posible."""
    ok = ~np.isnan(valores)
    valores, evento = valores[ok], evento[ok]
    filas = []
    for u in umbrales:
        aviso = valores <= u if avisar_si_menor else valores >= u
        filas.append({"umbral": float(u), **tabla(aviso, evento)})
    cumplen = [f for f in filas if f["pod"] is not None and f["far"] is not None
               and f["pod"] >= CRITERIOS["pod_minimo"] and f["far"] <= CRITERIOS["far_maximo"]]
    con_csi = [f for f in filas if f["csi"] is not None]
    return {"cumple": max(cumplen, key=lambda f: f["csi"]) if cumplen else None,
            "mejor_posible": max(con_csi, key=lambda f: f["csi"]) if con_csi else None}

def confiabilidad(prob: np.ndarray, evento: np.ndarray) -> Dict[str, Any]:
    """
    ¿'15 %' significa 15 de cada 100? Por bandas, con un mínimo de casos para juzgar.
    calibrada = True si todas las bandas con suficientes casos cumplen; None si ninguna tiene casos.
    """
    bandas, juzgadas, fallan = [], 0, 0
    for lo, hi in BANDAS_CONFIABILIDAD:
        m = (prob >= lo) & (prob < hi)
        if not m.any():
            continue
        prometido, ocurrido = float(prob[m].mean()), float(evento[m].mean())
        suficiente = int(m.sum()) >= MINIMO_CASOS_BANDA
        cumple = abs(prometido - ocurrido) <= TOLERANCIA_BANDA if suficiente else None
        juzgadas += suficiente
        fallan += cumple is False
        bandas.append({"banda": f"{lo:.0%}–{min(hi, 1):.0%}", "n": int(m.sum()),
                       "prometido": round(prometido, 3), "ocurrido": round(ocurrido, 3), "cumple": cumple})
    base = float(evento.mean())
    brier = float(np.mean((prob - evento) ** 2))
    referencia = base * (1 - base)
    return {"bandas": bandas, "brier": round(brier, 5),
            "mejora_sobre_frecuencia": round(1 - brier / referencia, 3) if referencia else None,
            "calibrada": (fallan == 0) if juzgadas else None}
