import json
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

class TareasClimaRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def crear(self, tipo: str, desde: Optional[date], hasta: Optional[date], usuario_id: Optional[str],
              departamentos: Optional[List[str]] = None) -> int:
        with self.engine.begin() as conn:
            return conn.execute(text(
                "INSERT INTO clima.tareas (tipo, desde, hasta, iniciada_por, departamentos) "
                "VALUES (:t, :d, :h, :u, :dep) RETURNING id"
            ), {"t": tipo, "d": desde, "h": hasta, "u": usuario_id, "dep": departamentos or None}).scalar()

    def hay_pendientes(self) -> bool:
        with self.engine.connect() as conn:
            return bool(conn.execute(text("SELECT EXISTS (SELECT 1 FROM clima.tareas WHERE estado = 'pendiente')")).scalar())

    def tomar_siguiente(self) -> Optional[Dict[str, Any]]:
        """La pendiente más antigua pasa a 'en_curso' (en una sola operación: nadie más la toma)."""
        with self.engine.begin() as conn:
            fila = conn.execute(text(
                """
                UPDATE clima.tareas SET estado = 'en_curso', iniciada_en = now()
                WHERE id = (SELECT id FROM clima.tareas WHERE estado = 'pendiente'
                            ORDER BY creada_en LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING id, tipo, desde, hasta, departamentos
                """
            )).mappings().first()
        return dict(fila) if fila else None

    def marcar_interrumpidas(self) -> int:
        """Las que quedaron 'en_curso' de un proceso que se cayó (quien llama tiene el candado)."""
        with self.engine.begin() as conn:
            return conn.execute(text(
                "UPDATE clima.tareas SET estado = 'error', terminada_en = now(), "
                "error = 'Se interrumpió (se reinició el servidor). Vuelve a lanzarla: lo ya cargado se salta.' "
                "WHERE estado = 'en_curso'"
            )).rowcount

    def agregar_paso(self, tarea_id: int, paso: Dict[str, Any]) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE clima.tareas SET pasos = pasos || CAST(:p AS jsonb) WHERE id = :id"),
                         {"id": tarea_id, "p": json.dumps([paso], ensure_ascii=False, default=str)})

    def terminar(self, tarea_id: int, estado: str, error: Optional[str] = None) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE clima.tareas SET estado = :e, error = :err, terminada_en = now() WHERE id = :id"),
                         {"id": tarea_id, "e": estado, "err": error})

    def cancelar(self, tarea_id: int) -> bool:
        with self.engine.begin() as conn:
            return conn.execute(text(
                "UPDATE clima.tareas SET estado = 'cancelada', terminada_en = now() WHERE id = :id AND estado = 'pendiente'"
            ), {"id": tarea_id}).rowcount > 0

    def cobertura(self) -> List[Dict[str, Any]]:
        """Por departamento: municipios, estaciones y cuántos municipios tienen estación de referencia."""
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                """
                WITH est AS (
                    SELECT left(e.codigo_divipola, 2) AS dep,
                           count(*) FILTER (WHERE e.mide_temperatura AND NOT e.ubicacion_dudosa) AS con_temperatura,
                           count(*) FILTER (WHERE e.mide_lluvia AND NOT e.ubicacion_dudosa) AS con_lluvia,
                           count(*) FILTER (WHERE e.ubicacion_dudosa) AS dudosas,
                           min(e.primera_obs) AS desde, max(e.ultima_obs) AS hasta
                    FROM clima.estaciones e WHERE e.codigo_divipola IS NOT NULL GROUP BY 1
                ), asig AS (
                    SELECT left(codigo_divipola, 2) AS dep, count(*) FILTER (WHERE codigo_estacion IS NOT NULL) AS con_estacion
                    FROM clima.estacion_municipio GROUP BY 1
                ), usuarios AS (
                    SELECT left(municipio_codigo, 2) AS dep, count(*) AS usuarios
                    FROM seguridad.usuarios WHERE activo AND municipio_codigo IS NOT NULL GROUP BY 1
                )
                SELECT m.codigo_departamento, m.departamento, count(*) AS municipios,
                       coalesce(max(asig.con_estacion), 0) AS municipios_con_estacion,
                       coalesce(max(est.con_temperatura), 0) AS estaciones_temperatura,
                       coalesce(max(est.con_lluvia), 0) AS estaciones_lluvia,
                       coalesce(max(est.dudosas), 0) AS estaciones_dudosas,
                       max(est.desde) AS datos_desde, max(est.hasta) AS datos_hasta,
                       coalesce(max(usuarios.usuarios), 0) AS usuarios
                FROM geo.municipios m
                LEFT JOIN est ON est.dep = m.codigo_departamento
                LEFT JOIN asig ON asig.dep = m.codigo_departamento
                LEFT JOIN usuarios ON usuarios.dep = m.codigo_departamento
                GROUP BY m.codigo_departamento, m.departamento
                ORDER BY coalesce(max(usuarios.usuarios), 0) DESC, m.departamento
                """
            )).mappings().all()
        return [dict(f) for f in filas]

    def listar(self, limite: int = 20) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                """
                SELECT t.id, t.tipo, t.desde, t.hasta, t.departamentos, t.estado, t.pasos, t.error, t.creada_en, t.iniciada_en,
                       t.terminada_en, u.nombre AS iniciada_por
                FROM clima.tareas t LEFT JOIN seguridad.usuarios u ON u.id = t.iniciada_por
                ORDER BY t.creada_en DESC LIMIT :l
                """
            ), {"l": limite}).mappings().all()
        return [dict(f) for f in filas]
