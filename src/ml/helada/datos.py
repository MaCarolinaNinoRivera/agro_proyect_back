from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine

logger = logging.getLogger(__name__)

ALTITUD_MAXIMA_AGRICOLA_M = 3600

_SQL_PARES = """
SELECT e.codigo_estacion, e.altitud_m, p.fecha_local, p.corrida, p.anticipacion_h,
       p.tmin_c, p.tmax_c, p.tmedia_c, p.altitud_celda_m,
       p.lluvia_mm, p.humedad_media_pct, p.humedad_min_pct,
       p.viento_medio_ms, p.viento_max_ms, p.viento_noche_ms,
       p.nubosidad_media_pct, p.nubosidad_noche_pct, p.radiacion_mj_m2,
       o.tmin_c AS observada
FROM clima.pronostico_diario_municipio p
JOIN clima.ejecuciones x ON x.modelo = p.modelo AND x.corrida = p.corrida AND x.estado = 'ok'
JOIN clima.estaciones e
  ON e.codigo_divipola = p.codigo_divipola AND e.mide_temperatura
 AND e.altitud_m IS NOT NULL AND NOT e.ubicacion_dudosa AND e.altitud_m <= :alt_max
JOIN clima.observacion_diaria o
  ON o.codigo_estacion = e.codigo_estacion AND o.fecha_local = p.fecha_local AND o.tmin_valida
WHERE p.modelo = 'gfs' AND p.fecha_local BETWEEN :desde AND :hasta
  AND p.anticipacion_h < 72 AND p.altitud_celda_m IS NOT NULL
"""

def cargar_pares(desde: date, hasta: date) -> pd.DataFrame:
    with get_engine().connect() as conn:
        df = pd.read_sql(text(_SQL_PARES), conn,
                         params={"desde": desde, "hasta": hasta, "alt_max": ALTITUD_MAXIMA_AGRICOLA_M})
    numericas = [c for c in df.columns if c not in ("codigo_estacion", "fecha_local", "corrida")]
    df[numericas] = df[numericas].astype(float)
    df["fecha_local"] = pd.to_datetime(df["fecha_local"])
    return df

def cargar_observadas() -> pd.DataFrame:
    """Todas las mínimas válidas: para la climatología y para 'la última noche medida'."""
    with get_engine().connect() as conn:
        df = pd.read_sql(text("SELECT codigo_estacion, fecha_local, tmin_c FROM clima.observacion_diaria "
                              "WHERE tmin_valida"), conn)
    df["fecha_local"] = pd.to_datetime(df["fecha_local"])
    df["tmin_c"] = df["tmin_c"].astype(float)
    return df

def cargar_oni() -> pd.DataFrame:
    """
    ONI mensual (El Niño / La Niña), que el sistema ya carga para el modelo de precios.
    Si la tabla no existe o cambia, el experimento sigue sin esa variable.
    """
    try:
        with get_engine().connect() as conn:
            df = pd.read_sql(text("SELECT mes, oni FROM mercado.oni_mensual"), conn)
        df["mes"] = pd.to_datetime(df["mes"]).dt.to_period("M")
        df["oni"] = df["oni"].astype(float)
        return df
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo leer el ONI (mercado.oni_mensual): %s. Se sigue sin esa variable.", exc)
        return pd.DataFrame(columns=["mes", "oni"])
