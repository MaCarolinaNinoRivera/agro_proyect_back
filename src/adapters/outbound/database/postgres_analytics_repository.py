import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.postgres_model_config_repository import PostgresModelConfigRepository
from src.adapters.outbound.database.postgres_model_usage_repository import PostgresModelUsageRepository
from src.core.logger import logger
from src.domain.analytics_entities import RecomendacionInteligente, TendenciaProducto
from src.ports.outbound.analytics_repository_port import AnalyticsRepositoryPort

def _float_o_none(valor) -> Optional[float]:
    return float(valor) if valor is not None else None

class PostgresAnalyticsRepository(AnalyticsRepositoryPort):
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()
        self._config_modelos = PostgresModelConfigRepository(self.engine)
        self._consumo_ia = PostgresModelUsageRepository(self.engine)

    def guardar_tendencia(self, t: TendenciaProducto) -> TendenciaProducto:
        query = text("""
            INSERT INTO analitica.tendencias_productos (
                producto_id, lote_id, periodo_inicio, periodo_fin,
                total_salidas, total_entradas, tendencia_porcentaje,
                demanda_promedio_diaria, demanda_proyectada, dias_proyeccion,
                stock_actual, dias_estimados_agotamiento, nivel_confianza, metadata_clima_contexto
            ) VALUES (
                :producto_id, :lote_id, :periodo_inicio, :periodo_fin,
                :total_salidas, :total_entradas, :tendencia_porcentaje,
                :demanda_promedio_diaria, :demanda_proyectada, :dias_proyeccion,
                :stock_actual, :dias_estimados_agotamiento, :nivel_confianza, CAST(:metadata AS jsonb)
            ) RETURNING id, calculado_en;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "producto_id": t.producto_id,
                "lote_id": t.lote_id,
                "periodo_inicio": t.periodo_inicio,
                "periodo_fin": t.periodo_fin,
                "total_salidas": t.total_salidas,
                "total_entradas": t.total_entradas,
                "tendencia_porcentaje": t.tendencia_porcentaje,
                "demanda_promedio_diaria": t.demanda_promedio_diaria,
                "demanda_proyectada": t.demanda_proyectada,
                "dias_proyeccion": t.dias_proyeccion,
                "stock_actual": t.stock_actual,
                "dias_estimados_agotamiento": t.dias_estimados_agotamiento,
                "nivel_confianza": t.nivel_confianza,
                "metadata": json.dumps(t.metadata_clima_contexto, default=str),
            }).fetchone()
        if fila:
            t.id = fila[0]
            t.calculado_en = fila[1]
        return t

    def obtener_ultimas_tendencias_por_lote(self, lote_id: int) -> List[dict]:
        query = text("""
            SELECT DISTINCT ON (t.producto_id)
                t.id, t.producto_id, p.nombre, p.unidad_medida,
                t.lote_id, l.nombre, t.periodo_inicio, t.periodo_fin,
                t.total_salidas, t.total_entradas, t.tendencia_porcentaje,
                t.demanda_promedio_diaria, t.demanda_proyectada, t.dias_proyeccion,
                t.stock_actual, t.dias_estimados_agotamiento, t.nivel_confianza,
                t.metadata_clima_contexto, t.calculado_en
            FROM analitica.tendencias_productos t
            LEFT JOIN inventario.productos p ON t.producto_id = p.id
            LEFT JOIN inventario.lotes_finca l ON t.lote_id = l.id
            WHERE t.lote_id = :lote_id
            ORDER BY t.producto_id, t.calculado_en DESC;
        """)
        with self.engine.connect() as conexion:
            filas = conexion.execute(query, {"lote_id": lote_id}).fetchall()
        return [
            {
                "id": r[0],
                "producto_id": r[1],
                "producto_nombre": r[2],
                "producto_unidad": r[3],
                "lote_id": r[4],
                "lote_nombre": r[5],
                "periodo_inicio": r[6],
                "periodo_fin": r[7],
                "total_salidas": float(r[8]),
                "total_entradas": float(r[9]),
                "tendencia_porcentaje": _float_o_none(r[10]),
                "demanda_promedio_diaria": float(r[11]),
                "demanda_proyectada": float(r[12]),
                "dias_proyeccion": r[13],
                "stock_actual": _float_o_none(r[14]),
                "dias_estimados_agotamiento": _float_o_none(r[15]),
                "nivel_confianza": r[16],
                "metadata_clima_contexto": r[17],
                "calculado_en": r[18],
            }
            for r in filas
        ]

    def guardar_recomendacion(self, rec: RecomendacionInteligente) -> RecomendacionInteligente:
        query = text("""
            INSERT INTO analitica.recomendaciones_inteligentes (
                usuario_id, producto_id, lote_id, tipo, prioridad, titulo, mensaje, datos_soporte
            ) VALUES (
                :usuario_id, :producto_id, :lote_id, :tipo, :prioridad, :titulo, :mensaje,
                CAST(:datos_soporte AS jsonb)
            ) RETURNING id, creado_en;
        """)
        with self.engine.begin() as conexion:
            soporte = rec.datos_soporte or {}
            fila = conexion.execute(query, {
                "usuario_id": rec.usuario_id,
                "producto_id": getattr(rec, "producto_id", None) or soporte.get("producto_id"),
                "lote_id": getattr(rec, "lote_id", None) or soporte.get("lote_id"),
                "prioridad": getattr(rec, "prioridad", None) or "MEDIA",
                "tipo": rec.tipo,
                "titulo": rec.titulo,
                "mensaje": rec.mensaje,
                "datos_soporte": json.dumps(rec.datos_soporte, default=str) if rec.datos_soporte else None,
            }).fetchone()
        if fila:
            rec.id = fila[0]
            rec.creado_en = fila[1]
        return rec

    def obtener_recomendaciones_por_usuario(
        self, usuario_id: str, solo_no_leidas: bool = False
    ) -> List[RecomendacionInteligente]:
        query = text(f"""
            SELECT id, usuario_id, tipo, titulo, mensaje, datos_soporte, leido, creado_en,
                   producto_id, lote_id, prioridad
            FROM analitica.recomendaciones_inteligentes
            WHERE usuario_id = :usuario_id
            {"AND leido = FALSE" if solo_no_leidas else ""}
            ORDER BY CASE prioridad WHEN 'ALTA' THEN 0 WHEN 'MEDIA' THEN 1 ELSE 2 END,
                     creado_en DESC;
        """)
        with self.engine.connect() as conexion:
            filas = conexion.execute(query, {"usuario_id": usuario_id}).fetchall()
        return [
            RecomendacionInteligente(
                id=r[0], usuario_id=str(r[1]), tipo=r[2], titulo=r[3],
                mensaje=r[4], datos_soporte=r[5], leido=r[6], creado_en=r[7],
                producto_id=r[8], lote_id=r[9], prioridad=r[10],
            )
            for r in filas
        ]

    def marcar_recomendacion_como_leida(self, recomendacion_id: int, usuario_id: Optional[str] = None) -> bool:
        """Marca una recomendación como leída. Con usuario_id, solo si es suya."""
        filtro = " AND usuario_id = :usuario_id" if usuario_id else ""
        query = text(f"""
            UPDATE analitica.recomendaciones_inteligentes
            SET leido = TRUE
            WHERE id = :id{filtro};
        """)
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"id": recomendacion_id, "usuario_id": usuario_id}).rowcount > 0

    def marcar_todas_como_leidas(self, usuario_id: str) -> int:
        """Marca como leídas todas las recomendaciones pendientes del usuario. Devuelve cuántas."""
        query = text("""
            UPDATE analitica.recomendaciones_inteligentes
            SET leido = TRUE
            WHERE usuario_id = :usuario_id AND leido = FALSE;
        """)
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"usuario_id": usuario_id}).rowcount

    def obtener_configuracion_modelo(self, codigo: str) -> Optional[Dict[str, Any]]:
        """Configuración activa del modelo de IA; None si no existe."""
        try:
            config = self._config_modelos.get_config_by_code(codigo)
        except ValueError:
            return None
        return {
            "nombre_modelo": config["model_name"],
            "parametros_extra": config["extra_params"],
        }

    def registrar_telemetria_ia(
        self,
        operacion: str,
        modelo: str,
        prompt_tokens: int,
        output_tokens: int,
        duracion: float,
        metadata: dict,
        proveedor: str = "gemini",
    ) -> None:
        """Registra el consumo de una llamada a la IA en auditores.consumo_ia_log."""
        self._consumo_ia.registrar_consumo(
            operacion=operacion,
            modelo=modelo,
            proveedor=proveedor,
            telemetry={
                "prompt_tokens": prompt_tokens or 0,
                "output_tokens": output_tokens or 0,
                "calls": 1,
            },
            metadata={**(metadata or {}), "duration_seconds": round(duracion or 0.0, 2)},
        )

    def guardar_precio_referencia(
        self, producto_id: int, ciudad_id: Optional[int], contexto_sipsa: dict
    ) -> bool:
        """
        Guarda el precio mayorista consultado. Si ya existe para ese producto,
        ciudad y fecha, lo actualiza (no se duplica al recalcular).
        Solo guarda precios por kg con estado OK.
        """
        precio = contexto_sipsa.get("precio_promedio")
        fecha = contexto_sipsa.get("fecha_referencia")
        unidad = str(contexto_sipsa.get("unidad_precio") or "").upper()
        if contexto_sipsa.get("estado_consulta") != "OK" or precio is None or not fecha or "KG" not in unidad:
            return False

        query = text("""
            INSERT INTO analitica.precios_referencia
                (producto_id, ciudad_id, producto_sipsa, mercado, precio_kg, fecha_referencia, fuente)
            VALUES (:producto_id, :ciudad_id, :producto_sipsa, :mercado, :precio_kg, :fecha, :fuente)
            ON CONFLICT (producto_id, COALESCE(ciudad_id, 0), fecha_referencia)
            DO UPDATE SET precio_kg = EXCLUDED.precio_kg,
                          producto_sipsa = EXCLUDED.producto_sipsa,
                          mercado = EXCLUDED.mercado,
                          consultado_en = CURRENT_TIMESTAMP;
        """)
        with self.engine.begin() as conexion:
            conexion.execute(query, {
                "producto_id": producto_id,
                "ciudad_id": ciudad_id,
                "producto_sipsa": contexto_sipsa.get("producto_sipsa"),
                "mercado": contexto_sipsa.get("mercado"),
                "precio_kg": float(precio),
                "fecha": fecha,
                "fuente": contexto_sipsa.get("fuente_oficial") or "SIPSA-DANE",
            })
        return True

    def obtener_ciudades_sipsa_activas(self) -> List[Dict[Any, Any]]:
        query = text("""
            SELECT id, departamento, municipio, codigo_dane
            FROM analitica.ciudades_sipsa
            WHERE activo = TRUE
            ORDER BY departamento, municipio ASC
        """)
        try:
            with self.engine.connect() as conexion:
                return [dict(fila._mapping) for fila in conexion.execute(query)]
        except Exception as e:
            logger.error(f"Error consultando ciudades SIPSA: {e}")
            return []

    def obtener_municipio_sipsa_por_id(self, ciudad_id: int) -> Optional[str]:
        query = text("""
            SELECT municipio FROM analitica.ciudades_sipsa
            WHERE id = :ciudad_id AND activo = TRUE
        """)
        try:
            with self.engine.connect() as conexion:
                fila = conexion.execute(query, {"ciudad_id": ciudad_id}).fetchone()
            return fila.municipio if fila else None
        except Exception as e:
            logger.error(f"Error buscando ciudad SIPSA por ID {ciudad_id}: {e}")
            return None
