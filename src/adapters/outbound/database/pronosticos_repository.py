from datetime import date
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine

def _filas(resultado) -> list[dict]:
    return [dict(f._mapping) for f in resultado]


class PronosticosRepository:
    def __init__(self, engine=None):
        self.engine = engine or get_engine()

    def ciudad_de_usuario(self, usuario_id: str) -> Optional[str]:
        with self.engine.connect() as c:
            return c.execute(text("""
                SELECT cs.municipio FROM seguridad.usuarios u
                JOIN analitica.ciudades_sipsa cs ON cs.id = u.ciudad_id
                WHERE u.id = :id
            """), {"id": usuario_id}).scalar()

    def productos_de_usuario(self, usuario_id: str) -> list[dict]:
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                SELECT id, nombre FROM inventario.productos
                WHERE usuario_id = :id AND nombre IS NOT NULL ORDER BY nombre
            """), {"id": usuario_id}))

    def pronosticos_vigentes(self, tipo: str) -> list[dict]:
        """Pronósticos vigentes del campeón de un tipo. 'mercado_nombre' es la central como se muestra."""
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                WITH nombres AS (
                    SELECT DISTINCT ON (mercado_norm) mercado_norm, mercado, central
                    FROM mercado.precios_semanales_central ORDER BY mercado_norm, id DESC)
                SELECT v.ciudad, v.mercado, n.mercado AS mercado_nombre, n.central AS central_nombre,
                       producto, horizonte, semana_base, semana_objetivo,
                       precio_base::float AS precio_base, cambio_esperado_pct::float AS cambio_esperado_pct,
                       rango_inferior_pct::float AS rango_inferior_pct, rango_superior_pct::float AS rango_superior_pct,
                       direccion, alerta, confiable, acierto_alertas::float AS acierto_alertas, n_alertas,
                       alertas_activas, motivo_confiabilidad, version_modelo, v.actualizado_en
                FROM ml.pronosticos_vigentes v
                LEFT JOIN nombres n ON n.mercado_norm = v.mercado AND v.mercado <> ''
                WHERE v.tipo = :tipo
            """), {"tipo": tipo}))

    def modelos(self, limite: int) -> list[dict]:
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                SELECT id, version, tipo, estado, horizontes, entrenamiento_desde, entrenamiento_hasta,
                       evaluacion_desde, evaluacion_hasta, n_series, n_filas, metricas, umbrales_alerta,
                       artefacto_bytes, LEFT(artefacto_sha256, 16) AS huella, version_codigo,
                       creado_en, promovido_en, retirado_en, notas
                FROM ml.modelos ORDER BY id DESC LIMIT :n
            """), {"n": limite}))

    def metricas_modelo(self, modelo_id: int, por_producto: bool) -> list[dict]:
        filtro = "" if por_producto else "AND ciudad = '' AND mercado = '' AND producto = ''"
        with self.engine.connect() as c:
            return _filas(c.execute(text(f"""
                SELECT horizonte, periodo, ciudad, mercado, producto, n, mae_pct::float, mae_regla_pct::float,
                       mejora_pct::float, acierto_direccion::float, n_alertas, acierto_alertas::float,
                       cobertura_rango::float
                FROM ml.metricas_modelo WHERE modelo_id = :id {filtro}
                ORDER BY horizonte, ciudad, mercado, producto
            """), {"id": modelo_id}))

    def monitoreo(self, tipo: str, horizonte: int, semanas: int, ciudad: str = "", mercado: str = "", producto: str = "") -> list[dict]:
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                SELECT ms.semana, m.version, ms.n, ms.mae_pct::float AS error_modelo_pct,
                       ms.mae_regla_pct::float AS error_regla_pct, ms.n_alertas, ms.aciertos_alertas,
                       ms.n_mov_grandes, ms.mov_anunciados, ms.n_rango, ms.en_rango, ms.pinball_pct::float AS pinball_pct
                FROM ml.monitoreo_semanal ms JOIN ml.modelos m ON m.id = ms.modelo_id
                WHERE m.tipo = :tipo AND ms.horizonte = :h AND ms.ciudad = :c AND ms.mercado = :mer AND ms.producto = :p
                ORDER BY ms.semana DESC, m.version DESC LIMIT :n
            """), {"tipo": tipo, "h": horizonte, "c": ciudad, "mer": mercado, "p": producto, "n": semanas}))

    def confiabilidad(self, tipo: str, horizonte: int) -> list[dict]:
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                SELECT ciudad, mercado, producto, alertas_activas, n_alertas, acierto_alertas::float,
                       semanas_evaluadas, motivo, actualizado_en
                FROM ml.confiabilidad WHERE tipo = :tipo AND horizonte = :h ORDER BY ciudad, mercado, producto
            """), {"tipo": tipo, "h": horizonte}))

    def alarmas(self, solo_pendientes: bool, limite: int) -> list[dict]:
        filtro = "WHERE NOT atendida" if solo_pendientes else ""
        with self.engine.connect() as c:
            return _filas(c.execute(text(f"""
                SELECT id, tipo, severidad, modelo_id, ciudad, mercado, producto, mensaje, detalle,
                       creada_en, atendida, atendida_en, nota_atencion
                FROM ml.alarmas {filtro} ORDER BY creada_en DESC LIMIT :n
            """), {"n": limite}))

    def atender_alarma(self, alarma_id: int, usuario_id: str, nota: Optional[str]) -> bool:
        with self.engine.begin() as c:
            return c.execute(text("""
                UPDATE ml.alarmas SET atendida = TRUE, atendida_por = :u, atendida_en = now(), nota_atencion = :nota
                WHERE id = :id AND NOT atendida
            """), {"id": alarma_id, "u": usuario_id, "nota": nota}).rowcount > 0

    def ejecuciones(self, tarea: Optional[str], tipo_modelo: Optional[str], limite: int) -> list[dict]:
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                SELECT e.id, e.tipo AS tarea, e.tipo_modelo, e.estado, e.origen, m.version, e.datos_hasta, e.filas,
                       e.detalle, e.error, e.iniciada_en, e.terminada_en, e.duracion_segundos::float
                FROM ml.ejecuciones e LEFT JOIN ml.modelos m ON m.id = e.modelo_id
                WHERE (CAST(:tarea AS text) IS NULL OR e.tipo = :tarea)
                  AND (CAST(:tipo AS text) IS NULL OR e.tipo_modelo = :tipo)
                ORDER BY e.id DESC LIMIT :n
            """), {"tarea": tarea, "tipo": tipo_modelo, "n": limite}))

    def ejecucion_en_curso(self, tarea: str, tipo_modelo: str, minutos: int = 90) -> Optional[int]:
        """Un entrenamiento del modelo central puede durar varios minutos: la ventana es de 90."""
        with self.engine.connect() as c:
            return c.execute(text("""
                SELECT id FROM ml.ejecuciones WHERE tipo = :t AND tipo_modelo = :tm AND estado = 'EN_CURSO'
                  AND iniciada_en > now() - make_interval(mins => :m) ORDER BY id DESC LIMIT 1
            """), {"t": tarea, "tm": tipo_modelo, "m": minutos}).scalar()

    def evaluados(self, tipo: str, horizonte: int, semanas: int, ciudad: str = "", mercado: str = "",
                  producto: str = "") -> list[dict]:
        """Pronósticos ya evaluados de un tipo y horizonte, en las últimas N semanas evaluadas."""
        with self.engine.connect() as c:
            return _filas(c.execute(text("""
                WITH base AS (
                    SELECT p.* FROM ml.pronosticos p JOIN ml.modelos m ON m.id = p.modelo_id
                    WHERE m.tipo = :tipo AND p.horizonte = :h AND p.evaluado_en IS NOT NULL)
                SELECT direccion, alerta, cambio_real_pct::float AS cambio_real_pct,
                       cambio_esperado_pct::float AS cambio_esperado_pct, cambio_crudo_pct::float AS cambio_crudo_pct,
                       error_abs_pct::float AS error_abs_pct, rango_inferior_pct::float AS rango_inferior_pct,
                       rango_superior_pct::float AS rango_superior_pct, acerto_direccion, semana_objetivo
                FROM base
                WHERE semana_objetivo > (SELECT MAX(semana_objetivo) FROM base) - (:semanas * 7)
                  AND (:ciudad = '' OR ciudad = :ciudad)
                  AND (:mercado = '' OR mercado = :mercado)
                  AND (:producto = '' OR producto = :producto)
            """), {"tipo": tipo, "h": horizonte, "semanas": semanas, "ciudad": ciudad, "mercado": mercado,
                   "producto": producto}))

    def campeon(self, tipo: str) -> Optional[dict]:
        with self.engine.connect() as c:
            f = c.execute(text("""
                SELECT id, version, tipo, promovido_en, entrenamiento_desde, entrenamiento_hasta, evaluacion_desde,
                       evaluacion_hasta, n_series, n_filas, metricas, umbrales_alerta, artefacto_bytes
                FROM ml.modelos WHERE estado = 'CAMPEON' AND tipo = :tipo LIMIT 1
            """), {"tipo": tipo}).mappings().first()
        return dict(f) if f else None

    def estado_operativo(self, tipo: str) -> dict:
        """Última ejecución de cada tarea, alarmas pendientes, confiabilidad y pronósticos vigentes."""
        with self.engine.connect() as c:
            ultimas = _filas(c.execute(text("""
                SELECT DISTINCT ON (tipo) tipo AS tarea, estado, origen, iniciada_en, terminada_en,
                       duracion_segundos::float AS duracion_segundos, datos_hasta, error
                FROM ml.ejecuciones WHERE tipo_modelo = :tipo ORDER BY tipo, id DESC
            """), {"tipo": tipo}))
            alarmas = c.execute(text("""
                SELECT COUNT(*) FILTER (WHERE severidad = 'ALTA'), COUNT(*) FROM ml.alarmas
                WHERE NOT atendida AND (mensaje LIKE '[' || :tipo || ']%' OR (:tipo = 'lightgbm_global' AND mensaje NOT LIKE '[%'))
            """), {"tipo": tipo}).one()
            confiabilidad = _filas(c.execute(text("""
                SELECT horizonte, COUNT(*) FILTER (WHERE alertas_activas) AS activas, COUNT(*) AS series
                FROM ml.confiabilidad WHERE tipo = :tipo GROUP BY horizonte ORDER BY horizonte
            """), {"tipo": tipo}))
            vigentes = c.execute(text("""
                SELECT COUNT(DISTINCT (ciudad, mercado, producto)), COUNT(*) FILTER (WHERE alerta), MAX(semana_base),
                       COUNT(DISTINCT ciudad), COUNT(DISTINCT mercado) FILTER (WHERE mercado <> '')
                FROM ml.pronosticos_vigentes WHERE tipo = :tipo
            """), {"tipo": tipo}).one()
        return {"ultimas_ejecuciones": ultimas,
                "alarmas_pendientes": {"altas": alarmas[0], "total": alarmas[1]},
                "confiabilidad": confiabilidad,
                "pronosticos_vigentes": {"series": vigentes[0], "alertas": vigentes[1], "semana_base": vigentes[2],
                                         "ciudades": vigentes[3], "centrales": vigentes[4]}}
