import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

_COLUMNAS_PRONOSTICO = (
    "codigo_divipola", "fecha_local", "anticipacion_h",
    "tmin_c", "tmax_c", "tmedia_c", "tmin_corregida_c", "tmax_corregida_c", "tmedia_corregida_c",
    "ajuste_altitud_c", "altitud_celda_m", "altitud_municipio_m",
    "lluvia_mm", "humedad_media_pct", "humedad_min_pct",
    "viento_medio_ms", "viento_max_ms", "viento_noche_ms",
    "nubosidad_media_pct", "nubosidad_noche_pct", "radiacion_mj_m2",
)

def _json(valor: Dict[str, Any]) -> str:
    return json.dumps(valor, ensure_ascii=False, default=str)

class ClimaRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def obtener_ejecucion(self, modelo: str, corrida: datetime) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            fila = conn.execute(
                text("SELECT * FROM clima.ejecuciones WHERE modelo = :m AND corrida = :c"),
                {"m": modelo, "c": corrida},
            ).mappings().first()
        return dict(fila) if fila else None

    def registrar_espera(self, modelo: str, corrida: datetime, detalle: Dict[str, Any]) -> None:
        """La corrida aún no está publicada completa. Cuenta un intento; no toca una corrida ya 'ok'."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.ejecuciones (modelo, corrida, estado, intentos, detalle)
                    VALUES (:m, :c, 'esperando', 1, CAST(:d AS jsonb))
                    ON CONFLICT (modelo, corrida) DO UPDATE SET
                        intentos = clima.ejecuciones.intentos + 1,
                        detalle = EXCLUDED.detalle
                    WHERE clima.ejecuciones.estado <> 'ok'
                    """
                ),
                {"m": modelo, "c": corrida, "d": _json(detalle)},
            )

    def iniciar(self, modelo: str, corrida: datetime) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.ejecuciones (modelo, corrida, estado, intentos)
                    VALUES (:m, :c, 'en_curso', 1)
                    ON CONFLICT (modelo, corrida) DO UPDATE SET
                        estado = 'en_curso', intentos = clima.ejecuciones.intentos + 1,
                        iniciada_en = now(), terminada_en = NULL, error = NULL
                    """
                ),
                {"m": modelo, "c": corrida},
            )

    def terminar(self, modelo: str, corrida: datetime, estado: str, datos: Dict[str, Any]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE clima.ejecuciones SET
                        estado = :estado, terminada_en = now(),
                        pasos_leidos = :pasos, municipios = :municipios, dias = :dias, filas = :filas,
                        duracion_s = :duracion, error = :error, detalle = CAST(:detalle AS jsonb)
                    WHERE modelo = :m AND corrida = :c
                    """
                ),
                {
                    "m": modelo, "c": corrida, "estado": estado,
                    "pasos": datos.get("pasos_leidos"), "municipios": datos.get("municipios"),
                    "dias": datos.get("dias"), "filas": datos.get("filas"),
                    "duracion": datos.get("duracion_s"), "error": datos.get("error"),
                    "detalle": _json(datos.get("detalle", {})),
                },
            )

    def ultima_corrida_ok(self, modelo: str) -> Optional[datetime]:
        with self.engine.connect() as conn:
            return conn.execute(
                text("SELECT max(corrida) FROM clima.ejecuciones WHERE modelo = :m AND estado = 'ok'"),
                {"m": modelo},
            ).scalar()

    def ejecuciones_recientes(self, limite: int = 10) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT id, modelo, corrida, estado, intentos, pasos_leidos, municipios, dias, filas,
                           duracion_s, error, iniciada_en, terminada_en
                    FROM clima.ejecuciones ORDER BY corrida DESC LIMIT :l
                    """
                ),
                {"l": limite},
            ).mappings().all()
        return [dict(f) for f in filas]

    def municipios_con_altitud(self) -> List[Tuple[str, float, float, Optional[float]]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT codigo_divipola, latitud, longitud, altitud_m FROM geo.municipios ORDER BY 1")
            ).all()
        return [(f[0], float(f[1]), float(f[2]), float(f[3]) if f[3] is not None else None) for f in filas]

    def guardar_pronostico(self, modelo: str, corrida: datetime, filas: Sequence[Dict[str, Any]]) -> None:
        """Reemplaza el pronóstico de esa corrida (si se reprocesa, no quedan filas viejas)."""
        columnas = ", ".join(_COLUMNAS_PRONOSTICO)
        valores = ", ".join(f":{c}" for c in _COLUMNAS_PRONOSTICO)
        with self.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM clima.pronostico_diario_municipio WHERE modelo = :m AND corrida = :c"),
                {"m": modelo, "c": corrida},
            )
            conn.execute(
                text(
                    f"INSERT INTO clima.pronostico_diario_municipio (modelo, corrida, {columnas}) "
                    f"VALUES (:modelo, :corrida, {valores})"
                ),
                [{"modelo": modelo, "corrida": corrida, **f} for f in filas],
            )

    def pronostico_vigente(self, codigo: str) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT * FROM clima.pronostico_vigente WHERE codigo_divipola = :c ORDER BY fecha_local"),
                {"c": codigo},
            ).mappings().all()
        return [dict(f) for f in filas]

    def abrir_alarma(self, tipo: str, severidad: str, mensaje: str, detalle: Dict[str, Any]) -> None:
        """Una sola abierta por tipo: si ya existe, se actualiza su mensaje."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO clima.alarmas (tipo, severidad, mensaje, detalle)
                    VALUES (:t, :s, :msg, CAST(:d AS jsonb))
                    ON CONFLICT (tipo) WHERE resuelta_en IS NULL AND atendida_en IS NULL
                    DO UPDATE SET mensaje = EXCLUDED.mensaje, detalle = EXCLUDED.detalle,
                                  severidad = EXCLUDED.severidad
                    """
                ),
                {"t": tipo, "s": severidad, "msg": mensaje, "d": _json(detalle)},
            )

    def alarma_atendida_desde(self, tipo: str, desde: Optional[datetime]) -> bool:
        """¿Un admin ya atendió una alarma de este tipo después de la última corrida buena?"""
        with self.engine.connect() as conn:
            return bool(conn.execute(
                text(
                    """
                    SELECT EXISTS (SELECT 1 FROM clima.alarmas
                                   WHERE tipo = :t AND atendida_en IS NOT NULL
                                     AND (CAST(:desde AS timestamptz) IS NULL OR atendida_en > :desde))
                    """
                ),
                {"t": tipo, "desde": desde},
            ).scalar())

    def resolver_alarmas(self, tipos: Sequence[str]) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                text(
                    "UPDATE clima.alarmas SET resuelta_en = now() "
                    "WHERE tipo = ANY(:t) AND resuelta_en IS NULL AND atendida_en IS NULL"
                ),
                {"t": list(tipos)},
            ).rowcount

    def atender_alarma(self, alarma_id: int, usuario_id: Optional[str], nota: Optional[str]) -> bool:
        with self.engine.begin() as conn:
            return conn.execute(
                text(
                    "UPDATE clima.alarmas SET atendida_en = now(), atendida_por = :u, nota = :n "
                    "WHERE id = :id AND atendida_en IS NULL"
                ),
                {"id": alarma_id, "u": usuario_id, "n": nota},
            ).rowcount > 0

    def alarmas(self, solo_abiertas: bool = True, limite: int = 20) -> List[Dict[str, Any]]:
        filtro = "WHERE resuelta_en IS NULL AND atendida_en IS NULL" if solo_abiertas else ""
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(f"SELECT * FROM clima.alarmas {filtro} ORDER BY creada_en DESC LIMIT :l"), {"l": limite}
            ).mappings().all()
        return [dict(f) for f in filas]
