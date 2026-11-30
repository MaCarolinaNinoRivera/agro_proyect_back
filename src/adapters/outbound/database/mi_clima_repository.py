import json
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.clima_entities import GRADIENTE_C_POR_M

MINIMO_NOCHES_POR_ANIO = 10
MINIMO_COMPARACIONES_SESGO = 60

_SQL_NORMALES = """
INSERT INTO clima.normales_estacion_mes (
    codigo_estacion, mes, anios, noches_validas, tmin_media_c, tmax_media_c,
    noches_3c, noches_2c, noches_0c, noches_3c_min_anio, noches_3c_max_anio, lluvia_diaria_media_mm)
SELECT codigo_estacion, mes,
       count(*) FILTER (WHERE n_tmin >= :min_anio),
       coalesce(sum(n_tmin), 0),
       sum(s_tmin) / NULLIF(sum(n_tmin), 0),
       sum(s_tmax) / NULLIF(sum(n_tmax), 0),
       sum(c3)::numeric / NULLIF(sum(n_tmin), 0),
       sum(c2)::numeric / NULLIF(sum(n_tmin), 0),
       sum(c0)::numeric / NULLIF(sum(n_tmin), 0),
       min(c3::numeric / n_tmin) FILTER (WHERE n_tmin >= :min_anio),
       max(c3::numeric / n_tmin) FILTER (WHERE n_tmin >= :min_anio),
       sum(s_lluvia) / NULLIF(sum(n_lluvia), 0)
FROM (
    SELECT codigo_estacion,
           extract(month FROM fecha_local)::smallint AS mes,
           extract(year FROM fecha_local)::int AS anio,
           count(*) FILTER (WHERE tmin_valida) AS n_tmin,
           sum(tmin_c) FILTER (WHERE tmin_valida) AS s_tmin,
           count(*) FILTER (WHERE tmax_valida) AS n_tmax,
           sum(tmax_c) FILTER (WHERE tmax_valida) AS s_tmax,
           count(*) FILTER (WHERE tmin_valida AND tmin_c <= 3) AS c3,
           count(*) FILTER (WHERE tmin_valida AND tmin_c <= 2) AS c2,
           count(*) FILTER (WHERE tmin_valida AND tmin_c <= 0) AS c0,
           count(*) FILTER (WHERE lluvia_valida) AS n_lluvia,
           sum(lluvia_mm) FILTER (WHERE lluvia_valida) AS s_lluvia
    FROM clima.observacion_diaria
    GROUP BY 1, 2, 3
) por_anio
GROUP BY codigo_estacion, mes
HAVING coalesce(sum(n_tmin), 0) >= 15 OR coalesce(sum(n_lluvia), 0) >= 15
"""

_SQL_SESGO = f"""
INSERT INTO clima.sesgo_estacion (codigo_estacion, sesgo_tmin_c, comparaciones, desde)
SELECT e.codigo_estacion,
       avg(p.tmin_c + ({GRADIENTE_C_POR_M}) * (e.altitud_m - p.altitud_celda_m) - o.tmin_c),
       count(*), min(p.fecha_local)
FROM clima.pronostico_diario_municipio p
JOIN clima.ejecuciones x ON x.modelo = p.modelo AND x.corrida = p.corrida AND x.estado = 'ok'
JOIN clima.estaciones e
  ON e.codigo_divipola = p.codigo_divipola AND e.altitud_m IS NOT NULL AND NOT e.ubicacion_dudosa
JOIN clima.observacion_diaria o
  ON o.codigo_estacion = e.codigo_estacion AND o.fecha_local = p.fecha_local AND o.tmin_valida
WHERE p.modelo = 'gfs' AND p.anticipacion_h BETWEEN 24 AND 47
  AND p.fecha_local >= :desde AND p.altitud_celda_m IS NOT NULL
GROUP BY e.codigo_estacion
HAVING count(*) >= :minimo
"""

class MiClimaRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def recalcular_normales(self) -> int:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM clima.normales_estacion_mes"))
            conn.execute(text(_SQL_NORMALES), {"min_anio": MINIMO_NOCHES_POR_ANIO})
            return conn.execute(text("SELECT count(*) FROM clima.normales_estacion_mes")).scalar()

    def recalcular_sesgos(self, desde: date) -> int:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM clima.sesgo_estacion"))
            conn.execute(text(_SQL_SESGO), {"desde": desde, "minimo": MINIMO_COMPARACIONES_SESGO})
            return conn.execute(text("SELECT count(*) FROM clima.sesgo_estacion")).scalar()

    def municipios(self) -> List[Dict[str, Any]]:
        """Todos los municipios, con su estación de referencia si tienen una."""
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                """
                SELECT m.codigo_divipola, a.codigo_estacion, e.nombre AS estacion_nombre,
                       a.distancia_km, a.diferencia_altitud_m
                FROM geo.municipios m
                LEFT JOIN clima.estacion_municipio a
                       ON a.codigo_divipola = m.codigo_divipola AND a.codigo_estacion IS NOT NULL
                LEFT JOIN clima.estaciones e
                       ON e.codigo_estacion = a.codigo_estacion AND NOT e.ubicacion_dudosa
                """
            )).mappings().all()
        return [dict(f) | {"codigo_estacion": f["codigo_estacion"] if f["estacion_nombre"] else None} for f in filas]

    def observaciones_recientes(self, estaciones: Sequence[str], desde: date) -> Dict[str, Dict[date, Dict]]:
        if not estaciones:
            return {}
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                """
                SELECT codigo_estacion, fecha_local, tmin_c, tmax_c, lluvia_mm, tmin_valida, tmax_valida, lluvia_valida
                FROM clima.observacion_diaria
                WHERE codigo_estacion = ANY(:e) AND fecha_local >= :d
                """
            ), {"e": list(estaciones), "d": desde}).mappings().all()
        resultado: Dict[str, Dict[date, Dict]] = {}
        for f in filas:
            resultado.setdefault(f["codigo_estacion"], {})[f["fecha_local"]] = {
                k: (float(f[k]) if f[k] is not None else None) for k in ("tmin_c", "tmax_c", "lluvia_mm")
            } | {k: f[k] for k in ("tmin_valida", "tmax_valida", "lluvia_valida")}
        return resultado

    def ultimas_mediciones(self, estaciones: Sequence[str], desde: date) -> Dict[str, Any]:
        if not estaciones:
            return {}
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                "SELECT codigo_estacion, max(hora_utc) FROM clima.observacion_horaria "
                "WHERE codigo_estacion = ANY(:e) AND hora_utc >= :d GROUP BY 1"
            ), {"e": list(estaciones), "d": desde}).all()
        return {f[0]: f[1] for f in filas}

    def normales(self) -> Dict[tuple, Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(text("SELECT * FROM clima.normales_estacion_mes")).mappings().all()
        return {(f["codigo_estacion"], f["mes"]): {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in f.items()}
                for f in filas}

    def sesgos(self) -> Dict[str, float]:
        with self.engine.connect() as conn:
            return {f[0]: float(f[1]) for f in conn.execute(
                text("SELECT codigo_estacion, sesgo_tmin_c FROM clima.sesgo_estacion")).all()}

    def pronostico_proximos(self, desde: date, hasta: date) -> Dict[str, List[Dict[str, Any]]]:
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                """
                SELECT codigo_divipola, fecha_local, tmin_corregida_c, tmax_corregida_c, lluvia_mm
                FROM clima.pronostico_vigente
                WHERE fecha_local BETWEEN :d AND :h ORDER BY fecha_local
                """
            ), {"d": desde, "h": hasta}).mappings().all()
        resultado: Dict[str, List[Dict[str, Any]]] = {}
        for f in filas:
            resultado.setdefault(f["codigo_divipola"], []).append({
                "fecha": f["fecha_local"], "tmin_c": _f(f["tmin_corregida_c"]),
                "tmax_c": _f(f["tmax_corregida_c"]), "lluvia_mm": _f(f["lluvia_mm"])})
        return resultado

    def guardar_resumenes(self, filas: Sequence[Dict[str, Any]]) -> None:
        if not filas:
            return
        columnas = list(filas[0].keys())
        valores = ", ".join(
            f"CAST(:{c} AS jsonb)" if c in ("tendencia", "proximos") else f":{c}" for c in columnas)
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM clima.resumen_municipio"))
            conn.execute(
                text(f"INSERT INTO clima.resumen_municipio ({', '.join(columnas)}) VALUES ({valores})"),
                [{**f, "tendencia": json.dumps(f["tendencia"], default=str),
                  "proximos": json.dumps(f["proximos"], default=str)} for f in filas],
            )

    def resumen(self, codigo_divipola: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            fila = conn.execute(text(
                """
                SELECT r.*, m.municipio, m.departamento
                FROM clima.resumen_municipio r JOIN geo.municipios m USING (codigo_divipola)
                WHERE r.codigo_divipola = :c
                """
            ), {"c": codigo_divipola}).mappings().first()
        return {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in fila.items()} if fila else None

    def municipio_de_usuario(self, usuario_id: str) -> Optional[str]:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT municipio_codigo FROM seguridad.usuarios WHERE id = :u"),
                                {"u": usuario_id}).scalar()

    def oni_actual(self) -> Optional[Dict[str, Any]]:
        try:
            with self.engine.connect() as conn:
                fila = conn.execute(text(
                    "SELECT mes, oni FROM mercado.oni_mensual WHERE oni IS NOT NULL ORDER BY mes DESC LIMIT 1"
                )).first()
            return {"mes": fila[0], "oni": float(fila[1])} if fila else None
        except Exception:
            return None

def _f(v) -> Optional[float]:
    return float(v) if v is not None else None
