from datetime import date
from typing import Optional

import pandas as pd
from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine

class VisualRepository:
    def __init__(self, engine=None):
        self.engine = engine or get_engine()

    def productos(self) -> pd.DataFrame:
        """Productos con precio en las últimas 8 semanas publicadas, con su grupo y en cuántas centrales."""
        return pd.read_sql(text("""
            WITH ultima AS (SELECT MAX(semana_inicio) AS s FROM mercado.precios_semanales_central)
            SELECT producto_norm, MIN(producto) AS producto, MAX(grupo) AS grupo,
                   COUNT(DISTINCT mercado_norm) AS centrales
            FROM mercado.precios_semanales_central, ultima
            WHERE semana_inicio >= ultima.s - 56
            GROUP BY producto_norm ORDER BY producto_norm
        """), self.engine)

    def ultimas_semanas(self, producto_norm: str, semanas: int = 30) -> pd.DataFrame:
        """Un producto en TODAS las centrales, en sus últimas N semanas, con la ubicación de cada ciudad."""
        return pd.read_sql(text("""
            WITH ultima AS (SELECT MAX(semana_inicio) AS s FROM mercado.precios_semanales_central WHERE producto_norm = :p)
            SELECT p.semana_inicio, p.semana_fin, p.mercado_norm, p.mercado, p.ciudad, p.central, p.producto,
                   p.precio_medio::float AS precio, p.precio_minimo::float AS minimo, p.precio_maximo::float AS maximo,
                   g.departamento, g.codigo_departamento, g.latitud::float AS latitud, g.longitud::float AS longitud
            FROM mercado.precios_semanales_central p
            CROSS JOIN ultima
            LEFT JOIN mercado.ciudades_geo g ON g.ciudad_norm = mercado.normalizar_mercado(p.ciudad)
            WHERE p.producto_norm = :p AND p.semana_inicio > ultima.s - (:semanas * 7)
        """), self.engine, params={"p": producto_norm, "semanas": semanas})

    def serie(self, mercado_norm: str, producto_norm: str, desde: Optional[date] = None) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT semana_inicio, semana_fin, precio_medio::float AS precio,
                   precio_minimo::float AS minimo, precio_maximo::float AS maximo
            FROM mercado.precios_semanales_central
            WHERE mercado_norm = :m AND producto_norm = :p AND (CAST(:desde AS date) IS NULL OR semana_inicio >= :desde)
            ORDER BY semana_inicio
        """), self.engine, params={"m": mercado_norm, "p": producto_norm, "desde": desde})

    def central_de_la_ciudad(self, ciudad: str, producto_norm: str, semanas: int = 26) -> Optional[dict]:
        """La central de la ciudad que más semanas reportó el producto recientemente (con su pronóstico)."""
        fila = pd.read_sql(text("""
            SELECT mercado_norm AS mercado, MAX(mercado) AS nombre, MAX(ciudad) AS ciudad, COUNT(DISTINCT semana_inicio) AS semanas
            FROM mercado.precios_semanales_central
            WHERE mercado.normalizar_mercado(ciudad) = mercado.normalizar_mercado(:c) AND producto_norm = :p
              AND semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
            GROUP BY mercado_norm
            ORDER BY semanas DESC, mercado_norm
            LIMIT 1
        """), self.engine, params={"c": ciudad, "p": producto_norm, "semanas": semanas})
        if fila.empty:
            return None
        r = fila.iloc[0]
        return {"mercado": r.mercado, "nombre": r.nombre, "ciudad": r.ciudad, "distancia_km": 0}

    def serie_ciudad(self, ciudad: str, producto_norm: str, desde: Optional[date] = None) -> pd.DataFrame:
        """Promedio semanal de las centrales de una ciudad (si la central elegida no tiene el producto)."""
        return pd.read_sql(text("""
            SELECT semana_inicio, MIN(semana_fin) AS semana_fin, AVG(precio_medio)::float AS precio,
                   MIN(precio_minimo)::float AS minimo, MAX(precio_maximo)::float AS maximo
            FROM mercado.precios_semanales_central
            WHERE mercado.normalizar_mercado(ciudad) = mercado.normalizar_mercado(:c) AND producto_norm = :p
              AND (CAST(:desde AS date) IS NULL OR semana_inicio >= :desde)
            GROUP BY semana_inicio ORDER BY semana_inicio
        """), self.engine, params={"c": ciudad, "p": producto_norm, "desde": desde})

    def nombres_productos(self, mercado: Optional[str] = None, ciudad: Optional[str] = None,
                          semanas: int = 26) -> list[str]:
        """Productos reportados en las últimas semanas por una central, una ciudad o todo el país."""
        d = pd.read_sql(text("""
            SELECT DISTINCT producto_norm
            FROM mercado.precios_semanales_central
            WHERE semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
              AND (CAST(:m AS text) IS NULL OR mercado_norm = :m)
              AND (CAST(:c AS text) IS NULL OR mercado.normalizar_mercado(ciudad) = mercado.normalizar_mercado(:c))
            ORDER BY producto_norm
        """), self.engine, params={"m": mercado, "c": ciudad, "semanas": semanas})
        return d.producto_norm.tolist()

    def central_mas_cercana(self, ciudad: str, producto_norm: str, semanas: int = 8) -> Optional[dict]:
        """
        La central más cercana a la ciudad (en km, en línea recta) que reportó el producto en las
        últimas semanas. None si la ciudad no tiene coordenadas o nadie lo reporta.
        Si dos centrales están a la misma distancia (misma ciudad), gana la que más semanas reportó.
        """
        d = pd.read_sql(text("""
            WITH origen AS (
                SELECT latitud::float AS lat, longitud::float AS lon
                FROM mercado.ciudades_geo
                WHERE ciudad_norm = mercado.normalizar_mercado(:c)
                LIMIT 1
            ), candidatas AS (
                SELECT p.mercado_norm, MAX(p.mercado) AS nombre, MAX(p.ciudad) AS ciudad,
                       COUNT(DISTINCT p.semana_inicio) AS semanas,
                       MAX(g.latitud)::float AS lat, MAX(g.longitud)::float AS lon
                FROM mercado.precios_semanales_central p
                JOIN mercado.ciudades_geo g ON g.ciudad_norm = mercado.normalizar_mercado(p.ciudad)
                WHERE p.producto_norm = :p
                  AND p.semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
                GROUP BY p.mercado_norm
            )
            SELECT c.mercado_norm, c.nombre, c.ciudad, c.semanas,
                   ROUND((6371 * 2 * ASIN(SQRT(
                       POWER(SIN(RADIANS(c.lat - o.lat) / 2), 2)
                       + COS(RADIANS(o.lat)) * COS(RADIANS(c.lat)) * POWER(SIN(RADIANS(c.lon - o.lon) / 2), 2)
                   )))::numeric) AS distancia_km
            FROM candidatas c CROSS JOIN origen o
            ORDER BY distancia_km, c.semanas DESC
            LIMIT 1
        """), self.engine, params={"c": ciudad, "p": producto_norm, "semanas": semanas})
        if d.empty:
            return None
        fila = d.iloc[0]
        return {"mercado": fila.mercado_norm, "nombre": fila.nombre, "ciudad": fila.ciudad,
                "distancia_km": int(fila.distancia_km)}

    def precios_recientes(self, mercados: Optional[list] = None, semanas: int = 30) -> pd.DataFrame:
        """Los precios de las últimas `semanas` (de todas las centrales, o solo de `mercados`)."""
        filtro = "AND mercado_norm = ANY(:m)" if mercados else ""
        return pd.read_sql(text(f"""
            SELECT semana_inicio, mercado_norm, producto_norm, producto, grupo, precio_medio::float AS precio_medio
            FROM mercado.precios_semanales_central
            WHERE semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
              {filtro}
        """), self.engine, params={"semanas": semanas, **({"m": list(mercados)} if mercados else {})})

    def centrales_recientes(self, semanas: int = 8) -> pd.DataFrame:
        """Cada central que reportó precios en las últimas semanas, con su departamento, coordenadas y productos."""
        return pd.read_sql(text("""
            SELECT p.mercado_norm AS mercado, MAX(p.mercado) AS nombre, MAX(p.ciudad) AS ciudad,
                   g.codigo_departamento, MAX(g.departamento) AS departamento,
                   MAX(g.latitud)::float AS latitud, MAX(g.longitud)::float AS longitud,
                   COUNT(DISTINCT p.producto_norm) AS productos
            FROM mercado.precios_semanales_central p
            JOIN mercado.ciudades_geo g ON g.ciudad_norm = mercado.normalizar_mercado(p.ciudad)
            WHERE p.semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
            GROUP BY p.mercado_norm, g.codigo_departamento
        """), self.engine, params={"semanas": semanas})

    def precios_central(self, mercado_norm: str, semanas: int = 8) -> pd.DataFrame:
        """
        Para cada producto de una central: su última semana reportada (dentro de las últimas
        `semanas`) y la semana anterior a esa, para calcular el cambio.
        """
        return pd.read_sql(text("""
            WITH semanas AS (
                SELECT producto_norm, MAX(producto) AS producto, MAX(grupo) AS grupo, semana_inicio,
                       AVG(precio_medio)::float AS precio,
                       ROW_NUMBER() OVER (PARTITION BY producto_norm ORDER BY semana_inicio DESC) AS n
                FROM mercado.precios_semanales_central
                WHERE mercado_norm = :m
                  AND semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - (:semanas * 7)
                GROUP BY producto_norm, semana_inicio
            )
            SELECT a.producto_norm, a.producto, a.grupo, a.semana_inicio, a.precio,
                   b.precio AS precio_anterior, b.semana_inicio AS semana_anterior
            FROM semanas a
            LEFT JOIN semanas b ON b.producto_norm = a.producto_norm AND b.n = 2
            WHERE a.n = 1
            ORDER BY a.grupo, a.producto
        """), self.engine, params={"m": mercado_norm, "semanas": semanas})

    def cobertura(self, mercados: list[str], productos: list[str], desde: date) -> dict[str, int]:
        """Cuántos de esos productos reportó cada central desde la fecha dada."""
        if not mercados or not productos:
            return {}
        d = pd.read_sql(text("""
            SELECT mercado_norm, COUNT(DISTINCT producto_norm) AS n
            FROM mercado.precios_semanales_central
            WHERE mercado_norm = ANY(:ms) AND producto_norm = ANY(:ps) AND semana_inicio >= :desde
            GROUP BY mercado_norm
        """), self.engine, params={"ms": list(mercados), "ps": list(productos), "desde": desde})
        return {r.mercado_norm: int(r.n) for r in d.itertuples()}

    def serie_pais(self, producto_norm: str) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT semana_inicio, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY precio_medio)::float AS precio
            FROM mercado.precios_semanales_central WHERE producto_norm = :p GROUP BY 1 ORDER BY 1
        """), self.engine, params={"p": producto_norm})

    def pronosticos(self, mercado_norm: str, productos: list[str]) -> pd.DataFrame:
        """Pronósticos vigentes del modelo por central, con su rango, para el "abanico"."""
        if not productos:
            return pd.DataFrame()
        return pd.read_sql(text("""
            SELECT producto, horizonte, semana_base, semana_objetivo, precio_base::float AS precio_base,
                   cambio_esperado_pct::float AS cambio_pct, rango_inferior_pct::float AS inferior_pct,
                   rango_superior_pct::float AS superior_pct, direccion, alerta, confiable, version_modelo, razones
            FROM ml.pronosticos_vigentes
            WHERE tipo = 'lightgbm_semanal_central' AND mercado = :m AND producto = ANY(:ps)
        """), self.engine, params={"m": mercado_norm, "ps": list(productos)})
