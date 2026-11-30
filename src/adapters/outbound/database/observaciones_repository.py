from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

TAMANO_LOTE = 5000

class ObservacionesRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_estaciones(self, estaciones: Sequence[Dict[str, Any]]) -> None:
        if not estaciones:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.estaciones (
                        codigo_estacion, nombre, departamento, municipio_texto, codigo_divipola,
                        latitud, longitud, altitud_m, mide_temperatura, mide_lluvia, primera_obs, ultima_obs
                    ) VALUES (
                        :codigo_estacion, :nombre, :departamento, :municipio_texto, :codigo_divipola,
                        :latitud, :longitud, :altitud_m, :mide_temperatura, :mide_lluvia, :primera_obs, :ultima_obs
                    )
                    ON CONFLICT (codigo_estacion) DO UPDATE SET
                        nombre = EXCLUDED.nombre,
                        departamento = EXCLUDED.departamento,
                        municipio_texto = EXCLUDED.municipio_texto,
                        codigo_divipola = COALESCE(EXCLUDED.codigo_divipola, clima.estaciones.codigo_divipola),
                        latitud = EXCLUDED.latitud,
                        longitud = EXCLUDED.longitud,
                        altitud_m = COALESCE(EXCLUDED.altitud_m, clima.estaciones.altitud_m),
                        mide_temperatura = clima.estaciones.mide_temperatura OR EXCLUDED.mide_temperatura,
                        mide_lluvia = clima.estaciones.mide_lluvia OR EXCLUDED.mide_lluvia,
                        primera_obs = LEAST(clima.estaciones.primera_obs, EXCLUDED.primera_obs),
                        ultima_obs = GREATEST(clima.estaciones.ultima_obs, EXCLUDED.ultima_obs),
                        actualizado_en = now()
                    """
                ),
                list(estaciones),
            )

    def altitudes_conocidas(self) -> Dict[str, Tuple[float, float, Optional[float]]]:
        with self.engine.connect() as conn:
            filas = conn.execute(text("SELECT codigo_estacion, latitud, longitud, altitud_m FROM clima.estaciones")).all()
        return {f[0]: (float(f[1]), float(f[2]), float(f[3]) if f[3] is not None else None) for f in filas}

    def codigos_estaciones(self, variable: str, departamentos: Optional[Sequence[str]] = None) -> List[str]:
        """Estaciones que miden la variable; si se indican departamentos (fragmentos), solo las de esos."""
        columna = "mide_temperatura" if variable == "temperatura" else "mide_lluvia"
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(f"SELECT codigo_estacion, departamento FROM clima.estaciones WHERE {columna} ORDER BY 1")
            ).all()
        if not departamentos:
            return [f[0] for f in filas]
        from src.domain.geo_entities import normalizar
        buscados = [normalizar(d) for d in departamentos]
        return [f[0] for f in filas if any(b in normalizar(f[1] or "") for b in buscados)]

    def departamentos_cargados(self) -> List[str]:
        """Nombres de los departamentos que ya tienen estaciones guardadas."""
        with self.engine.connect() as conn:
            return list(conn.execute(text(
                "SELECT DISTINCT m.departamento FROM clima.estaciones e "
                "JOIN geo.municipios m ON m.codigo_divipola = e.codigo_divipola ORDER BY 1")).scalars())

    def nombres_departamentos(self, codigos: Sequence[str]) -> Dict[str, str]:
        """Código DIVIPOLA del departamento (2 dígitos) → nombre."""
        with self.engine.connect() as conn:
            filas = conn.execute(text(
                "SELECT DISTINCT codigo_departamento, departamento FROM geo.municipios "
                "WHERE codigo_departamento = ANY(:c)"), {"c": list(codigos)}).all()
        return {f[0]: f[1] for f in filas}

    def municipios_por_nombre(self) -> Dict[Tuple[str, str], Tuple[str, float, float]]:
        """(departamento_norm, municipio_norm) → (código, latitud, longitud de la cabecera)."""
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT departamento_norm, municipio_norm, codigo_divipola, latitud, longitud FROM geo.municipios")
            ).all()
        return {(f[0], f[1]): (f[2], float(f[3]), float(f[4])) for f in filas}

    def guardar_horarias(self, filas: Iterable[Dict[str, Any]]) -> int:
        """Inserta o actualiza por lotes. La llave única evita duplicados al recolectar dos veces."""
        sql = text(
            """
            INSERT INTO clima.observacion_horaria (
                variable, codigo_estacion, codigo_sensor, hora_utc, minimo, maximo, media, suma, lecturas
            ) VALUES (
                :variable, :codigo_estacion, :codigo_sensor, :hora_utc, :minimo, :maximo, :media, :suma, :lecturas
            )
            ON CONFLICT (variable, codigo_estacion, codigo_sensor, hora_utc) DO UPDATE SET
                minimo = EXCLUDED.minimo, maximo = EXCLUDED.maximo, media = EXCLUDED.media,
                suma = EXCLUDED.suma, lecturas = EXCLUDED.lecturas, cargado_en = now()
            """
        )
        total, lote = 0, []
        for fila in filas:
            lote.append(fila)
            if len(lote) >= TAMANO_LOTE:
                with self.engine.begin() as conn:
                    conn.execute(sql, lote)
                total += len(lote)
                lote = []
        if lote:
            with self.engine.begin() as conn:
                conn.execute(sql, lote)
            total += len(lote)
        return total

    def ultima_hora(self, variable: str) -> Optional[datetime]:
        with self.engine.connect() as conn:
            return conn.execute(
                text("SELECT max(hora_utc) FROM clima.observacion_horaria WHERE variable = :v"), {"v": variable}
            ).scalar()

    def horas_de_estacion(self, codigo: str, desde: datetime, hasta: datetime) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT variable, codigo_sensor, hora_utc, minimo, maximo, media, suma, lecturas
                    FROM clima.observacion_horaria
                    WHERE codigo_estacion = :c AND hora_utc >= :d AND hora_utc < :h
                    ORDER BY hora_utc
                    """
                ),
                {"c": codigo, "d": desde, "h": hasta},
            ).mappings().all()
        return [
            {**f, **{k: float(f[k]) if f[k] is not None else None for k in ("minimo", "maximo", "media", "suma")}}
            for f in filas
        ]

    def estaciones_con_datos(self, desde: datetime, hasta: datetime) -> List[str]:
        with self.engine.connect() as conn:
            return list(conn.execute(
                text("SELECT DISTINCT codigo_estacion FROM clima.observacion_horaria "
                     "WHERE hora_utc >= :d AND hora_utc < :h ORDER BY 1"),
                {"d": desde, "h": hasta},
            ).scalars())

    def guardar_diarios(self, dias: Sequence[Dict[str, Any]]) -> None:
        if not dias:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.observacion_diaria (
                        codigo_estacion, fecha_local, tmin_c, tmax_c, tmedia_c, horas_temperatura,
                        lluvia_mm, horas_lluvia, tmin_valida, tmax_valida, lluvia_valida, problemas
                    ) VALUES (
                        :codigo_estacion, :fecha_local, :tmin_c, :tmax_c, :tmedia_c, :horas_temperatura,
                        :lluvia_mm, :horas_lluvia, :tmin_valida, :tmax_valida, :lluvia_valida, :problemas
                    )
                    ON CONFLICT (codigo_estacion, fecha_local) DO UPDATE SET
                        tmin_c = EXCLUDED.tmin_c, tmax_c = EXCLUDED.tmax_c, tmedia_c = EXCLUDED.tmedia_c,
                        horas_temperatura = EXCLUDED.horas_temperatura, lluvia_mm = EXCLUDED.lluvia_mm,
                        horas_lluvia = EXCLUDED.horas_lluvia, tmin_valida = EXCLUDED.tmin_valida,
                        tmax_valida = EXCLUDED.tmax_valida, lluvia_valida = EXCLUDED.lluvia_valida,
                        problemas = EXCLUDED.problemas, calculado_en = now()
                    """
                ),
                list(dias),
            )

    def resumen_diario(self, desde: date, hasta: date) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            fila = conn.execute(
                text(
                    """
                    SELECT count(*) AS dias, count(DISTINCT codigo_estacion) AS estaciones,
                           count(*) FILTER (WHERE tmin_valida) AS con_minima,
                           count(*) FILTER (WHERE lluvia_valida) AS con_lluvia,
                           count(*) FILTER (WHERE tmin_valida AND tmin_c <= 0) AS heladas_0c,
                           count(*) FILTER (WHERE tmin_valida AND tmin_c <= 3) AS minimas_3c_o_menos
                    FROM clima.observacion_diaria WHERE fecha_local BETWEEN :d AND :h
                    """
                ),
                {"d": desde, "h": hasta},
            ).mappings().one()
        return dict(fila)

    def iniciar_recoleccion(self, variable: str, desde: datetime, hasta: datetime, estaciones: int) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                text("INSERT INTO clima.recolecciones (variable, desde, hasta, estaciones, estado) "
                     "VALUES (:v, :d, :h, :e, 'en_curso') RETURNING id"),
                {"v": variable, "d": desde, "h": hasta, "e": estaciones},
            ).scalar()

    def terminar_recoleccion(self, id_: int, estado: str, filas: int, error: Optional[str] = None) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE clima.recolecciones SET estado = :e, filas = :f, error = :err, terminada_en = now() "
                     "WHERE id = :id"),
                {"id": id_, "e": estado, "f": filas, "err": error},
            )
