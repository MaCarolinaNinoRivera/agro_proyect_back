import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

MINUTOS_MAXIMOS_CARGA = 30


class GeoAdminRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_municipios(self, filas: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        sql = text(
            """
            INSERT INTO geo.municipios (
                codigo_divipola, codigo_departamento, departamento, departamento_norm,
                municipio, municipio_norm, tipo, latitud, longitud
            ) VALUES (
                :codigo_divipola, :codigo_departamento, :departamento, :departamento_norm,
                :municipio, :municipio_norm, :tipo, :latitud, :longitud
            )
            ON CONFLICT (codigo_divipola) DO UPDATE SET
                codigo_departamento = EXCLUDED.codigo_departamento,
                departamento        = EXCLUDED.departamento,
                departamento_norm   = EXCLUDED.departamento_norm,
                municipio           = EXCLUDED.municipio,
                municipio_norm      = EXCLUDED.municipio_norm,
                tipo                = EXCLUDED.tipo,
                latitud             = EXCLUDED.latitud,
                longitud            = EXCLUDED.longitud,
                -- Si la cabecera se movió, la altitud anterior ya no sirve
                altitud_m = CASE
                    WHEN geo.municipios.latitud  IS DISTINCT FROM EXCLUDED.latitud
                      OR geo.municipios.longitud IS DISTINCT FROM EXCLUDED.longitud
                    THEN NULL ELSE geo.municipios.altitud_m END,
                actualizado_en = now()
            RETURNING (xmax = 0) AS insertado
            """
        )
        insertados = 0
        with self.engine.begin() as conn:
            for fila in filas:
                if conn.execute(sql, fila).scalar():
                    insertados += 1
            total = conn.execute(text("SELECT count(*) FROM geo.municipios")).scalar()
            sobrantes = conn.execute(
                text("SELECT codigo_divipola FROM geo.municipios WHERE codigo_divipola <> ALL(:c) ORDER BY 1"),
                {"c": [f["codigo_divipola"] for f in filas]},
            ).scalars().all()
        return {
            "insertados": insertados,
            "actualizados": len(filas) - insertados,
            "total_en_tabla": total,
            "sobrantes": list(sobrantes),
        }

    def municipios_para_altitud(self, todos: bool) -> List[Tuple[str, float, float]]:
        filtro = "" if todos else "WHERE altitud_m IS NULL"
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(f"SELECT codigo_divipola, latitud, longitud FROM geo.municipios {filtro}")
            ).all()
        return [(f[0], float(f[1]), float(f[2])) for f in filas]

    def guardar_altitudes(self, altitudes: Dict[str, float], fuente: str) -> None:
        if not altitudes:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE geo.municipios
                    SET altitud_m = :altitud, altitud_fuente = :fuente,
                        altitud_consultada_en = now(), actualizado_en = now()
                    WHERE codigo_divipola = :codigo
                    """
                ),
                [{"codigo": c, "altitud": a, "fuente": fuente} for c, a in altitudes.items()],
            )

    def altitudes(self, codigos: Sequence[str]) -> Dict[str, Optional[float]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT codigo_divipola, altitud_m FROM geo.municipios WHERE codigo_divipola = ANY(:c)"),
                {"c": list(codigos)},
            ).all()
        return {f[0]: (float(f[1]) if f[1] is not None else None) for f in filas}

    def municipios_para_cruce(self) -> List[Tuple[str, str, str]]:
        with self.engine.connect() as conn:
            return [tuple(f) for f in conn.execute(
                text("SELECT codigo_divipola, departamento_norm, municipio_norm FROM geo.municipios")
            ).all()]

    def coordenadas_municipios(self) -> List[Tuple[str, float, float]]:
        with self.engine.connect() as conn:
            filas = conn.execute(text("SELECT codigo_divipola, latitud, longitud FROM geo.municipios")).all()
        return [(f[0], float(f[1]), float(f[2])) for f in filas]

    def guardar_cercanas(self, cercanas: Sequence[Tuple[str, int, float]]) -> None:
        if not cercanas:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE geo.municipios
                    SET ciudad_sipsa_cercana_id = :ciudad_id, distancia_ciudad_sipsa_km = :km,
                        actualizado_en = now()
                    WHERE codigo_divipola = :codigo
                    """
                ),
                [{"codigo": c, "ciudad_id": i, "km": km} for c, i, km in cercanas],
            )

    def ciudades_sipsa(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT c.id, c.departamento, c.municipio, c.activo, c.municipio_codigo,
                           m.latitud, m.longitud
                    FROM analitica.ciudades_sipsa c
                    LEFT JOIN geo.municipios m ON m.codigo_divipola = c.municipio_codigo
                    ORDER BY c.id
                    """
                )
            ).mappings().all()
        return [dict(f) for f in filas]

    def equivalencias(self) -> Dict[int, str]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text("SELECT ciudad_sipsa_id, codigo_divipola FROM geo.equivalencias_ciudades_sipsa")
            ).all()
        return {f[0]: f[1] for f in filas}

    def guardar_equivalencia(self, ciudad_id: int, codigo: str, usuario_id: Optional[str], nota: Optional[str]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO geo.equivalencias_ciudades_sipsa (ciudad_sipsa_id, codigo_divipola, nota, definida_por)
                    VALUES (:ciudad_id, :codigo, :nota, :usuario_id)
                    ON CONFLICT (ciudad_sipsa_id) DO UPDATE SET
                        codigo_divipola = EXCLUDED.codigo_divipola, nota = EXCLUDED.nota,
                        definida_por = EXCLUDED.definida_por, definida_en = now()
                    """
                ),
                {"ciudad_id": ciudad_id, "codigo": codigo, "nota": nota, "usuario_id": usuario_id},
            )

    def enlazar_ciudades(self, enlaces: Sequence[Tuple[int, str]]) -> None:
        if not enlaces:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE analitica.ciudades_sipsa SET municipio_codigo = :codigo, codigo_dane = :codigo "
                    "WHERE id = :ciudad_id"
                ),
                [{"ciudad_id": i, "codigo": c} for i, c in enlaces],
            )

    def asignar_municipio_inicial_a_usuarios(self) -> Tuple[int, int]:
        """Municipio de su ciudad SIPSA para quien no tiene. Queda SIN confirmar: la app le pregunta."""
        with self.engine.begin() as conn:
            asignados = conn.execute(
                text(
                    """
                    UPDATE seguridad.usuarios u
                    SET municipio_codigo = c.municipio_codigo
                    FROM analitica.ciudades_sipsa c
                    WHERE u.ciudad_id = c.id
                      AND u.municipio_codigo IS NULL
                      AND c.municipio_codigo IS NOT NULL
                    """
                )
            ).rowcount
            sin_municipio = conn.execute(
                text("SELECT count(*) FROM seguridad.usuarios WHERE municipio_codigo IS NULL")
            ).scalar()
        return asignados, sin_municipio

    def resumen(self) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            municipios = conn.execute(text(
                "SELECT count(*) AS total, count(altitud_m) AS con_altitud, "
                "count(ciudad_sipsa_cercana_id) AS con_ciudad_cercana FROM geo.municipios"
            )).mappings().one()
            ciudades = conn.execute(text(
                "SELECT count(*) AS activas, count(municipio_codigo) AS enlazadas "
                "FROM analitica.ciudades_sipsa WHERE activo"
            )).mappings().one()
            usuarios = conn.execute(text(
                """
                SELECT count(*) AS activos,
                       count(*) FILTER (WHERE municipio_codigo IS NULL) AS sin_municipio,
                       count(*) FILTER (WHERE municipio_codigo IS NOT NULL
                                          AND municipio_confirmado_en IS NULL) AS sin_confirmar
                FROM seguridad.usuarios WHERE activo
                """
            )).mappings().one()
            ultima = conn.execute(text("SELECT max(id) FROM geo.cargas")).scalar()
        return {
            "municipios": dict(municipios),
            "ciudades_sipsa": dict(ciudades),
            "usuarios": dict(usuarios),
            "ultima_carga": self.obtener_carga(ultima) if ultima else None,
        }

    def hay_carga_en_curso(self) -> bool:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"""
                    UPDATE geo.cargas
                    SET estado = 'interrumpida', terminada_en = now(),
                        error = 'No terminó en {MINUTOS_MAXIMOS_CARGA} minutos (¿se reinició el servidor?).'
                    WHERE estado = 'en_curso'
                      AND iniciada_en < now() - interval '{MINUTOS_MAXIMOS_CARGA} minutes'
                    """
                )
            )
            return bool(conn.execute(text("SELECT EXISTS (SELECT 1 FROM geo.cargas WHERE estado = 'en_curso')")).scalar())

    def crear_carga(self, tipo: str, usuario_id: Optional[str], archivo: Optional[str], filas: Optional[int]) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                text(
                    """
                    INSERT INTO geo.cargas (tipo, iniciada_por, archivo_nombre, filas)
                    VALUES (:tipo, :usuario_id, :archivo, :filas)
                    RETURNING id
                    """
                ),
                {"tipo": tipo, "usuario_id": usuario_id, "archivo": archivo, "filas": filas},
            ).scalar()

    def actualizar_carga(self, carga_id: int, resumen: Dict[str, Any], estado: Optional[str] = None,
                         error: Optional[str] = None) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE geo.cargas
                    SET resumen = CAST(:resumen AS jsonb),
                        estado = COALESCE(:estado, estado),
                        error = COALESCE(:error, error),
                        terminada_en = CASE WHEN :estado IS NOT NULL AND :estado <> 'en_curso'
                                            THEN now() ELSE terminada_en END
                    WHERE id = :id
                    """
                ),
                {"id": carga_id, "resumen": json.dumps(resumen, ensure_ascii=False, default=str),
                 "estado": estado, "error": error},
            )

    def obtener_carga(self, carga_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            fila = conn.execute(
                text(
                    """
                    SELECT c.id, c.tipo, c.estado, c.archivo_nombre, c.filas, c.resumen, c.error,
                           c.iniciada_en, c.terminada_en, u.nombre AS iniciada_por
                    FROM geo.cargas c LEFT JOIN seguridad.usuarios u ON u.id = c.iniciada_por
                    WHERE c.id = :id
                    """
                ),
                {"id": carga_id},
            ).mappings().first()
        return dict(fila) if fila else None

    def listar_cargas(self, limite: int = 20) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            filas = conn.execute(
                text(
                    """
                    SELECT c.id, c.tipo, c.estado, c.archivo_nombre, c.filas, c.error,
                           c.iniciada_en, c.terminada_en, u.nombre AS iniciada_por
                    FROM geo.cargas c LEFT JOIN seguridad.usuarios u ON u.id = c.iniciada_por
                    ORDER BY c.iniciada_en DESC
                    LIMIT :limite
                    """
                ),
                {"limite": limite},
            ).mappings().all()
        return [dict(f) for f in filas]
