import math

import numpy as np

from src.ml.comun import UMBRALES_ALERTA

CLASES = ("SUBE", "ESTABLE", "BAJA")

def _log(pct) -> np.ndarray:
    return np.log1p(np.asarray(pct, dtype=float) / 100)

def clase_real(cambio_real_pct, horizonte: int, umbral: float | None = None) -> np.ndarray:
    """Movimiento real clasificado con el umbral de alerta (simétrico en escala logarítmica)."""
    u = math.log1p(UMBRALES_ALERTA[horizonte] if umbral is None else umbral)
    r = _log(cambio_real_pct)
    return np.where(r >= u, "SUBE", np.where(r <= -u, "BAJA", "ESTABLE"))

def clase_anunciada(cambio_pct, horizonte: int, umbral: float | None = None) -> np.ndarray:
    return clase_real(cambio_pct, horizonte, umbral)

def _division(a, b):
    return round(a / b, 4) if b else None

def matriz_confusion(anunciada, real_pct, horizonte: int, umbral: float | None = None) -> dict:
    """
    Matriz 3×3 (filas: lo anunciado; columnas: lo que pasó) y sus métricas por clase.
    También el acierto "por dirección" (el criterio menos exigente: la alerta acierta si el
    precio se movió hacia donde dijo, aunque sea poco).
    """
    anunciada = np.asarray(anunciada)
    real = clase_real(real_pct, horizonte, umbral)
    m = {a: {r: int(np.sum((anunciada == a) & (real == r))) for r in CLASES} for a in CLASES}
    total = int(len(anunciada))
    por_clase = {}
    for c in ("SUBE", "BAJA"):
        anunciados, ocurridos, aciertos = sum(m[c].values()), sum(m[a][c] for a in CLASES), m[c][c]
        p, s = _division(aciertos, anunciados), _division(aciertos, ocurridos)
        por_clase[c] = {"anunciados": anunciados, "ocurridos": ocurridos, "aciertos": aciertos,
                        "precision": p, "sensibilidad": s,
                        "f1": round(2 * p * s / (p + s), 4) if p and s else (0.0 if p is not None and s is not None else None)}
    alertas = anunciada != "ESTABLE"
    direccion_real = np.sign(np.asarray(real_pct, dtype=float))
    direccion_anunciada = np.where(anunciada == "SUBE", 1, -1)
    f1s = [v["f1"] for v in por_clase.values() if v["f1"] is not None]
    return {
        "clases": list(CLASES),
        "matriz": m,
        "total": total,
        "exactitud": _division(sum(m[c][c] for c in CLASES), total),
        "por_clase": por_clase,
        "f1_promedio": round(float(np.mean(f1s)), 4) if f1s else None,
        "errores_graves": m["SUBE"]["BAJA"] + m["BAJA"]["SUBE"],
        "falsas_alarmas": m["SUBE"]["ESTABLE"] + m["BAJA"]["ESTABLE"],
        "no_anunciados": m["ESTABLE"]["SUBE"] + m["ESTABLE"]["BAJA"],
        "alertas": int(alertas.sum()),
        "acierto_direccion_alertas": _division(int(np.sum(direccion_real[alertas] == direccion_anunciada[alertas])), int(alertas.sum())),
        "umbral_pct": round((UMBRALES_ALERTA[horizonte] if umbral is None else umbral) * 100, 2),
    }

def auc(puntaje, positivo) -> float | None:
    """Área bajo la curva ROC (Mann–Whitney): probabilidad de que un positivo tenga mayor puntaje que un negativo."""
    puntaje, positivo = np.asarray(puntaje, dtype=float), np.asarray(positivo, dtype=bool)
    n_pos, n_neg = positivo.sum(), (~positivo).sum()
    if n_pos == 0 or n_neg == 0:
        return None
    orden = np.argsort(puntaje, kind="mergesort")
    rangos = np.empty(len(puntaje))
    valores = puntaje[orden]
    i = 0
    while i < len(valores):
        j = i
        while j + 1 < len(valores) and valores[j + 1] == valores[i]:
            j += 1
        rangos[orden[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return round(float((rangos[positivo].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)), 4)

def auc_movimientos(crudo_pct, real_pct, horizonte: int) -> dict:
    """¿Qué tan bien ORDENA el modelo los casos? AUC para detectar subidas grandes y caídas grandes."""
    real = clase_real(real_pct, horizonte)
    crudo = _log(crudo_pct)
    return {"sube": auc(crudo, real == "SUBE"), "baja": auc(-crudo, real == "BAJA")}

def curva_umbrales(crudo_pct, real_pct, horizonte: int, umbrales=None) -> list[dict]:
    """
    Precisión y sensibilidad para distintos umbrales de alerta. Lo que cuenta como movimiento
    grande real queda FIJO (el umbral actual del horizonte); lo que varía es desde cuándo avisa.
    """
    umbrales = umbrales or [round(x, 3) for x in np.arange(0.02, 0.1501, 0.01)]
    real = clase_real(real_pct, horizonte)
    crudo = _log(crudo_pct)
    ocurridos = int(np.sum(real != "ESTABLE"))
    puntos = []
    for u in umbrales:
        lu = math.log1p(u)
        anunciada = np.where(crudo >= lu, "SUBE", np.where(crudo <= -lu, "BAJA", "ESTABLE"))
        alertas = anunciada != "ESTABLE"
        aciertos = int(np.sum(alertas & (anunciada == real)))
        p, s = _division(aciertos, int(alertas.sum())), _division(aciertos, ocurridos)
        puntos.append({"umbral_pct": round(u * 100, 1), "alertas": int(alertas.sum()), "aciertos": aciertos,
                       "precision": p, "sensibilidad": s,
                       "f1": round(2 * p * s / (p + s), 4) if p and s else None})
    return puntos

def pinball(real_pct, inferior_pct, superior_pct) -> float | None:
    """Pérdida de cuantiles promedio del rango (10 % y 90 %), en puntos porcentuales. Menor es mejor."""
    r, i, s = (np.asarray(x, dtype=float) for x in (real_pct, inferior_pct, superior_pct))
    valido = ~(np.isnan(r) | np.isnan(i) | np.isnan(s))
    if not valido.any():
        return None
    r, i, s = r[valido], i[valido], s[valido]
    p = lambda q, pred: np.maximum(q * (r - pred), (q - 1) * (r - pred))
    return round(float(np.mean((p(0.1, i) + p(0.9, s)) / 2)), 3)

def resumen_regresion(error_abs_pct, real_pct) -> dict:
    """Error del pronóstico frente a la regla "igual que la semana pasada" (que siempre dice 0 %)."""
    e, r = np.asarray(error_abs_pct, dtype=float), np.abs(np.asarray(real_pct, dtype=float))
    mae, regla = float(np.mean(e)), float(np.mean(r))
    return {"mae_pct": round(mae, 3), "mae_regla_pct": round(regla, 3),
            "mejora_pct": round((1 - mae / regla) * 100, 2) if regla else None,
            "rmse_pct": round(float(np.sqrt(np.mean(e ** 2))), 3)}
