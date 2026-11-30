import json
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Set

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.application.validacion_pronostico import Par

class ValidacionRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def pares(self, modelo: str, desde: date, hasta: date) -> List[Par]:
        """Cada pronóstico (de una corrida exitosa) junto a lo que midió la estación de ese municipio."""
        return self._pares(modelo, desde, hasta, incluir_dudosas=False)

    def _pares(self, modelo: str, desde: date, hasta: date, incluir_dudosas: bool) -> List[Par]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT e.codigo_estacion, p.fecha_local, p.anticipacion_h, p.tmin_c,
                           p.altitud_celda_m, e.altitud_m, o.tmin_c AS observada
                    FROM clima.pronostico_diario_municipio p
                    JOIN clima.ejecuciones x
                      ON x.modelo = p.modelo AND x.corrida = p.corrida AND x.estado = 'ok'
                    JOIN clima.estaciones e
                      ON e.codigo_divipola = p.codigo_divipola AND e.mide_temperatura AND e.altitud_m IS NOT NULL
                     AND (:todas OR NOT e.ubicacion_dudosa)
                    JOIN clima.observacion_diaria o
                      ON o.codigo_estacion = e.codigo_estacion AND o.fecha_local = p.fecha_local AND o.tmin_valida
                    WHERE p.modelo = :m AND p.fecha_local BETWEEN :d AND :h
                      AND p.anticipacion_h < 72 AND p.altitud_celda_m IS NOT NULL
                    """
                ),
                {"m": modelo, "d": desde, "h": hasta, "todas": incluir_dudosas},
            ).all()
        return [Par(f[0], f[1], int(f[2]), float(f[3]), float(f[4]), float(f[5]), float(f[6])) for f in filas]

    def minimas_observadas(self) -> Dict[str, Dict[date, float]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT codigo_estacion, fecha_local, tmin_c FROM clima.observacion_diaria WHERE tmin_valida")
            ).all()
        resultado: Dict[str, Dict[date, float]] = {}
        for codigo, fecha, valor in filas:
            resultado.setdefault(codigo, {})[fecha] = float(valor)
        return resultado

    def info_estaciones(self) -> Dict[str, Dict[str, Any]]:
        """Nombre, altitud y si reporta cada hora o con más frecuencia (cambia la precisión de la mínima)."""
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT e.codigo_estacion, e.nombre, e.altitud_m,
                           (SELECT mode() WITHIN GROUP (ORDER BY h.lecturas)
                            FROM clima.observacion_horaria h
                            WHERE h.codigo_estacion = e.codigo_estacion AND h.variable = 'temperatura') AS lecturas
                    FROM clima.estaciones e WHERE e.mide_temperatura
                    """
                )
            ).all()
        return {
            f[0]: {"nombre": f[1], "altitud_m": float(f[2]) if f[2] is not None else None,
                   "frecuencia": "una lectura por hora" if (f[3] or 1) <= 1 else "varias lecturas por hora"}
            for f in filas
        }

    def marcar_ubicaciones_dudosas(self, dudosas: Dict[str, str]) -> None:
        """Marca las estaciones dudosas (código → motivo). Las que no están en la lista se desmarcan."""
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE clima.estaciones SET ubicacion_dudosa = false, nota_ubicacion = NULL "
                              "WHERE ubicacion_dudosa AND NOT (codigo_estacion = ANY(:c))"), {"c": list(dudosas)})
            for codigo, nota in dudosas.items():
                conn.execute(text("UPDATE clima.estaciones SET ubicacion_dudosa = true, nota_ubicacion = :n "
                                  "WHERE codigo_estacion = :c"), {"c": codigo, "n": nota})

    def pares_todas_las_estaciones(self, modelo: str, desde: date, hasta: date) -> List[Par]:
        """Como pares(), pero incluyendo las marcadas como dudosas (para poder revisarlas de nuevo)."""
        return self._pares(modelo, desde, hasta, incluir_dudosas=True)

    def guardar_validacion(self, modelo, desde, hasta, parametros, resultados, veredicto, resumen) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                text(
                    """
                    INSERT INTO clima.validaciones (modelo, desde, hasta, parametros, resultados, veredicto, resumen)
                    VALUES (:m, :d, :h, CAST(:p AS jsonb), CAST(:r AS jsonb), :v, :s) RETURNING id
                    """
                ),
                {"m": modelo, "d": desde, "h": hasta, "p": json.dumps(parametros),
                 "r": json.dumps(resultados, ensure_ascii=False, default=str), "v": veredicto, "s": resumen},
            ).scalar()

    def ultima_validacion(self) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            fila = conn.execute(text("SELECT * FROM clima.validaciones ORDER BY creada_en DESC LIMIT 1")).mappings().first()
        return dict(fila) if fila else None

    def estaciones_candidatas(self, dias_minimos: int) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT e.codigo_estacion, e.nombre, e.codigo_divipola, e.latitud, e.longitud, e.altitud_m
                    FROM clima.estaciones e
                    WHERE e.mide_temperatura AND e.altitud_m IS NOT NULL AND NOT e.ubicacion_dudosa
                      AND (SELECT count(*) FROM clima.observacion_diaria o
                           WHERE o.codigo_estacion = e.codigo_estacion AND o.tmin_valida) >= :n
                    """
                ),
                {"n": dias_minimos},
            ).mappings().all()
        return [{**f, "latitud": float(f["latitud"]), "longitud": float(f["longitud"]),
                 "altitud_m": float(f["altitud_m"])} for f in filas]

    def municipios_de(self, departamentos: Sequence[str]) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    "SELECT codigo_divipola, municipio, latitud, longitud, altitud_m FROM geo.municipios "
                    "WHERE codigo_departamento = ANY(:d) AND altitud_m IS NOT NULL ORDER BY municipio"
                ),
                {"d": list(departamentos)},
            ).mappings().all()
        return [{**f, "latitud": float(f["latitud"]), "longitud": float(f["longitud"]),
                 "altitud_m": float(f["altitud_m"])} for f in filas]

    def asignaciones_revisadas(self) -> Set[str]:
        with self.engine.connect() as conn:
            return set(conn.execute(
                text("SELECT codigo_divipola FROM clima.estacion_municipio WHERE revisada")).scalars())

    def guardar_asignaciones(self, filas: Sequence[Dict[str, Any]]) -> None:
        if not filas:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.estacion_municipio
                        (codigo_divipola, codigo_estacion, metodo, distancia_km, diferencia_altitud_m, puntaje, nota)
                    VALUES (:codigo_divipola, :codigo_estacion, :metodo, :distancia_km, :diferencia_altitud_m, :puntaje, :nota)
                    ON CONFLICT (codigo_divipola) DO UPDATE SET
                        codigo_estacion = EXCLUDED.codigo_estacion, metodo = EXCLUDED.metodo,
                        distancia_km = EXCLUDED.distancia_km, diferencia_altitud_m = EXCLUDED.diferencia_altitud_m,
                        puntaje = EXCLUDED.puntaje, nota = EXCLUDED.nota, calculada_en = now()
                    WHERE NOT clima.estacion_municipio.revisada
                    """
                ),
                list(filas),
            )

    def asignar_a_mano(self, codigo_divipola: str, codigo_estacion: Optional[str],
                       usuario_id: Optional[str], nota: Optional[str]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.estacion_municipio
                        (codigo_divipola, codigo_estacion, metodo, nota, revisada, revisada_por, revisada_en)
                    VALUES (:c, :e, CASE WHEN :e IS NULL THEN 'sin_estacion' ELSE 'manual' END, :n, true, :u, now())
                    ON CONFLICT (codigo_divipola) DO UPDATE SET
                        codigo_estacion = EXCLUDED.codigo_estacion, metodo = EXCLUDED.metodo, nota = EXCLUDED.nota,
                        revisada = true, revisada_por = EXCLUDED.revisada_por, revisada_en = now(),
                        distancia_km = NULL, diferencia_altitud_m = NULL, puntaje = NULL
                    """
                ),
                {"c": codigo_divipola, "e": codigo_estacion, "n": nota, "u": usuario_id},
            )

    def asignaciones(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT a.codigo_divipola, m.municipio, m.altitud_m AS altitud_municipio_m,
                           a.codigo_estacion, e.nombre AS estacion, e.altitud_m AS altitud_estacion_m,
                           a.metodo, a.distancia_km, a.diferencia_altitud_m, a.nota, a.revisada, a.revisada_en
                    FROM clima.estacion_municipio a
                    JOIN geo.municipios m USING (codigo_divipola)
                    LEFT JOIN clima.estaciones e ON e.codigo_estacion = a.codigo_estacion
                    ORDER BY m.municipio
                    """
                )
            ).mappings().all()
        return [dict(f) for f in filas]
