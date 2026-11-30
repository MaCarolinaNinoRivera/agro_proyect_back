import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable

import holidays
import numpy as np
import pandas as pd

from src.ml.variables import CATEGORICAS, VARIABLES, construir_panel, ultima_semana_completa
from src.ml.variables_semanal import (CATEGORICAS_SEMANAL, GRUPOS_EXCLUIDOS, VARIABLES_SEMANAL,
                                      construir_panel_semanal, ultimo_sabado_completo)

UMBRAL_ESTABLE = np.log(1.03)
UMBRALES_ALERTA = {1: 0.05, 2: 0.08, 4: 0.08}
MINIMO_ACIERTO_ALERTAS = 60.0
MINIMO_ACIERTO_GLOBAL = 55.0
MINIMO_ALERTAS_PARA_JUZGAR = 5
CLAVES_SERIE = ["ciudad", "mercado", "producto"]

@dataclass(frozen=True)
class TipoModelo:
    nombre: str
    variables: list
    categoricas: list
    inicio_datos: date
    _panel: Callable = field(repr=False)
    _semana_base: Callable = field(repr=False)
    _ultimo_dato: Callable = field(repr=False)
    dias_maximos_sin_datos: int
    parametros: dict = field(default_factory=dict)

    def panel_hasta(self, repo, hasta: date) -> pd.DataFrame:
        """Panel con columnas comunes: semana, ciudad, mercado, producto, precio, variables, y_1, y_2, y_4."""
        return self._panel(repo, hasta, self.inicio_datos)

    def semana_base(self, repo, hoy: date) -> date:
        return self._semana_base(repo, hoy)

    def datos_al_dia(self, repo, hoy: date) -> tuple[bool, str]:
        ultimo = self._ultimo_dato(repo)
        if ultimo is None or (hoy - ultimo).days > self.dias_maximos_sin_datos:
            return False, f"Los precios no están al día (último dato: {ultimo}). No se pronostica con datos viejos."
        return True, ""

def _festivos(desde: date, hasta: date):
    return holidays.Colombia(years=range(desde.year - 1, hasta.year + 2))

def _panel_global(repo, hasta, inicio):
    p = construir_panel(repo.precios_semanales(inicio - timedelta(weeks=60)), repo.abastecimiento_semanal(),
                        repo.oni(), repo.grupos_de_productos(), hasta, _festivos(inicio, hasta))
    if not p.empty:
        p["mercado"] = ""
    return p

def _panel_central(repo, hasta, inicio):
    precios = repo.precios_semanales_central(inicio - timedelta(weeks=60), GRUPOS_EXCLUIDOS)
    return construir_panel_semanal(precios, repo.abastecimiento_semanal(), repo.oni(), hasta, _festivos(inicio, hasta))

def _base_central(repo, hoy):
    ultima = repo.ultima_semana_central()
    completa = ultimo_sabado_completo(hoy)
    return min(completa, ultima) if ultima else completa

TIPOS = {
    "lightgbm_global": TipoModelo(
        nombre="lightgbm_global", variables=VARIABLES, categoricas=CATEGORICAS, inicio_datos=date(2022, 2, 3),
        _panel=_panel_global, _semana_base=lambda repo, hoy: ultima_semana_completa(hoy),
        _ultimo_dato=lambda repo: repo.ultima_fecha_precios(), dias_maximos_sin_datos=6),
    "lightgbm_semanal_central": TipoModelo(
        nombre="lightgbm_semanal_central", variables=VARIABLES_SEMANAL, categoricas=CATEGORICAS_SEMANAL,
        inicio_datos=date(2016, 1, 2),
        _panel=_panel_central, _semana_base=_base_central,
        _ultimo_dato=lambda repo: repo.ultima_semana_central(), dias_maximos_sin_datos=21,
        parametros={"num_leaves": 31, "min_data_in_leaf": 300, "learning_rate": 0.05}),
}
TIPO_POR_DEFECTO = "lightgbm_global"

def tipos_activos() -> list[str]:
    """Tipos que el programador entrena, pronostica y evalúa (variable de entorno ML_TIPOS)."""
    valor = os.getenv("ML_TIPOS", ",".join(TIPOS))
    return [t.strip() for t in valor.split(",") if t.strip() in TIPOS]

def tipo(nombre: str | None) -> TipoModelo:
    nombre = nombre or TIPO_POR_DEFECTO
    if nombre not in TIPOS:
        raise ValueError(f"Tipo de modelo desconocido: {nombre}. Opciones: {', '.join(TIPOS)}")
    return TIPOS[nombre]

def matriz(panel: pd.DataFrame, variables: list, categorias: dict) -> pd.DataFrame:
    """Variables listas para el modelo, con EXACTAMENTE las categorías vistas al entrenar."""
    X = panel[variables].astype("float32").copy()
    for c, valores in categorias.items():
        X[c] = pd.Categorical(panel[c], categories=valores)
    return X

def es_grande(cambio_log, horizonte: int):
    """¿El modelo anuncia un cambio que supera el umbral de alerta?"""
    return np.abs(cambio_log) >= np.log(1 + UMBRALES_ALERTA[horizonte])

def oficial(cambio_log, horizonte: int, escala: float = 1.0):
    """
    El pronóstico oficial: "sin cambio grande" (como la regla simple), salvo cuando el modelo
    anuncia un cambio grande, multiplicado por la ESCALA de calibración aprendida en la validación.
    Se decide con el cambio YA calibrado: así, lo que se anuncia y lo que se publica siempre coinciden.
    """
    escalado = np.asarray(cambio_log) * escala
    return np.where(es_grande(escalado, horizonte), escalado, 0.0)

COBERTURA_OBJETIVO = 0.80
COBERTURA_MINIMA_PROMOCION = 76.0
COBERTURA_MAXIMA_PROMOCION = 86.0

def metricas_rango(real, inferior, superior, volatilidad=None, alpha: float = 0.20) -> dict:
    """
    Más allá de la cobertura (que se "cumple" ensanchando todo):
      - ancho_pct: el ancho promedio del rango, en %;
      - winkler_pct: el ancho, más una multa por cada precio real que cae fuera (menor es mejor);
      - cobertura_por_volatilidad: el 80 % es un promedio; aquí se ve si se cumple también en los
        productos estables y en los volátiles (por tercios de la volatilidad reciente).
    """
    real, inferior, superior = (np.asarray(x, dtype=float) for x in (real, inferior, superior))
    multa = np.where(real < inferior, (inferior - real) * 2 / alpha, np.where(real > superior, (real - superior) * 2 / alpha, 0.0))
    r = {"ancho_pct": round(float(np.mean(superior - inferior)) * 100, 2),
         "winkler_pct": round(float(np.mean(superior - inferior + multa)) * 100, 2)}
    if volatilidad is not None:
        v = np.asarray(volatilidad, dtype=float)
        valida = ~np.isnan(v)
        if valida.sum() >= 30:
            cortes = np.nanquantile(v[valida], [1 / 3, 2 / 3])
            grupos = {"baja": v <= cortes[0], "media": (v > cortes[0]) & (v <= cortes[1]), "alta": v > cortes[1]}
            dentro = (real >= inferior) & (real <= superior)
            r["cobertura_por_volatilidad"] = {g: round(float(np.mean(dentro[m & valida])) * 100, 1) for g, m in grupos.items()}
    return r

def aplicar_rango(p10, p90, factor: float = 1.0):
    """El rango, ensanchado (factor > 1) o angostado (< 1) alrededor de su centro."""
    inferior, superior = np.minimum(p10, p90), np.maximum(p10, p90)
    centro, medio_ancho = (inferior + superior) / 2, (superior - inferior) / 2
    return centro - factor * medio_ancho, centro + factor * medio_ancho

def calibrar_rango(real, p10, p90, objetivo: float = COBERTURA_OBJETIVO) -> float:
    """
    Factor (0,5 a 3) que hace que el rango contenga el precio real en el `objetivo` de los casos.
    Solo con datos de VALIDACIÓN (como la escala). La cobertura crece con el factor: búsqueda binaria.
    """
    real = np.asarray(real)
    cobertura = lambda f: float(np.mean((real >= aplicar_rango(p10, p90, f)[0]) & (real <= aplicar_rango(p10, p90, f)[1])))
    bajo, alto = 0.5, 3.0
    if cobertura(alto) < objetivo:
        return alto
    if cobertura(bajo) >= objetivo:
        return bajo
    for _ in range(30):
        medio = (bajo + alto) / 2
        bajo, alto = (medio, alto) if cobertura(medio) < objetivo else (bajo, medio)
    return round(alto, 4)

def calibrar_escala(real, crudo, horizonte: int) -> float:
    """Factor (0,2 a 1) que minimiza el error del pronóstico oficial. Solo con datos de VALIDACIÓN."""
    real, crudo = np.asarray(real), np.asarray(crudo)
    if es_grande(crudo, horizonte).sum() < 30:
        return 1.0
    candidatos = np.round(np.arange(0.2, 1.0001, 0.05), 2)
    errores = [np.mean(np.abs(real - oficial(crudo, horizonte, k))) for k in candidatos]
    return float(candidatos[int(np.argmin(errores))])

def pct(cambio_log) -> float:
    return float((np.exp(cambio_log) - 1) * 100)
