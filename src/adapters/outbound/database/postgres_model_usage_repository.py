from datetime import date
import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

logger = logging.getLogger(__name__)

ZONA_HORARIA = "America/Bogota"

class PostgresModelUsageRepository:
    """Tabla auditores.consumo_ia_log (telemetría de los modelos de IA)."""

    def __init__(self, db_engine: Optional[Engine] = None):
        self.db_engine = db_engine or get_engine()

    def registrar_consumo(
        self,
        operacion: str,
        modelo: str,
        proveedor: str,
        telemetry: dict,
        metadata: Optional[Dict[str, Any]] = None,
        usuario_id: Optional[str] = None,
        costo_estimado: Optional[float] = None,
    ) -> None:
        """Registra el consumo de IA. Si falla, solo lo deja en el log (no tumba el proceso)."""
        query = text("""
            INSERT INTO auditores.consumo_ia_log (
                usuario_id, operacion, modelo, proveedor,
                prompt_tokens, output_tokens, total_tokens,
                llamadas_api, duracion_segundos, costo_estimado, metadata
            ) VALUES (
                :usuario_id, :operacion, :modelo, :proveedor,
                :prompt_tokens, :output_tokens, :total_tokens,
                :llamadas_api, :duracion_segundos, :costo_estimado, CAST(:metadata AS jsonb)
            )
        """)

        meta = metadata or {}
        prompt = telemetry.get("prompt_tokens") or 0
        salida = telemetry.get("output_tokens") or 0

        if costo_estimado is None:
            costo_estimado = meta.get("creditos_estimados")

        params = {
            "usuario_id": usuario_id,
            "costo_estimado": costo_estimado,
            "operacion": operacion,
            "modelo": modelo,
            "proveedor": proveedor,
            "prompt_tokens": prompt,
            "output_tokens": salida,
            "total_tokens": telemetry.get("total_tokens") or (prompt + salida),
            "llamadas_api": telemetry.get("calls", 1),
            "duracion_segundos": round(float(meta.get("duration_seconds") or 0.0), 2),
            "metadata": json.dumps(meta, ensure_ascii=False, default=str),
        }

        try:
            with self.db_engine.begin() as conexion:
                if params["costo_estimado"] is None:
                    params["costo_estimado"] = self._calcular_costo(
                        conexion, modelo, proveedor, prompt, params["total_tokens"]
                    )
                conexion.execute(query, params)
            logger.info("📊 [Telemetry] Consumo de IA registrado exitosamente en la BD.")
        except Exception as e:
            logger.error(f"❌ [Telemetry Error] No se pudo guardar el consumo en BD: {e}")

    PROVEEDORES_LOCALES = {"ultralytics", "local", "yolo"}

    def _calcular_costo(self, conexion, modelo: str, proveedor: str, prompt: int, total: int) -> Optional[float]:
        """
        Costo en USD según los precios por millón de tokens de auditores.configuracion_modelo
        (parametros_extra.precio_entrada_millon y precio_salida_millon).
        La salida cobrada incluye el razonamiento del modelo: total − entrada.
        """
        if (proveedor or "").lower() in self.PROVEEDORES_LOCALES:
            return 0.0
        fila = conexion.execute(text("""
            SELECT parametros_extra FROM auditores.configuracion_modelo
            WHERE nombre_modelo = :modelo AND esta_activo
              AND parametros_extra ? 'precio_entrada_millon'
              AND parametros_extra ? 'precio_salida_millon'
            LIMIT 1;
        """), {"modelo": modelo}).fetchone()
        if not fila:
            logger.warning(f"⚠️ [Telemetry] Sin precios configurados para '{modelo}': costo desconocido.")
            return None
        precios = fila[0]
        entrada = float(precios["precio_entrada_millon"])
        salida = float(precios["precio_salida_millon"])
        return round(prompt / 1_000_000 * entrada + max(0, total - prompt) / 1_000_000 * salida, 6)

    def obtener_reporte_consumo(
        self, limite: int = 50, desde: Optional[date] = None, hasta: Optional[date] = None
    ) -> List[Dict[Any, Any]]:
        """Consumo más reciente primero, con filtro opcional de fechas (ambas incluidas)."""
        condiciones, params = [], {"limite": limite}
        if desde:
            condiciones.append("creado_en >= (CAST(:desde AS date)::timestamp AT TIME ZONE :zona)")
            params["desde"] = desde
        if hasta:
            condiciones.append("creado_en < ((CAST(:hasta AS date) + 1)::timestamp AT TIME ZONE :zona)")
            params["hasta"] = hasta
        params["zona"] = ZONA_HORARIA
        donde = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
        query = text(f"""
            SELECT id, usuario_id, operacion, modelo, proveedor, prompt_tokens, output_tokens,
                   total_tokens, llamadas_api, duracion_segundos, costo_estimado, metadata, creado_en
            FROM auditores.consumo_ia_log
            {donde}
            ORDER BY creado_en DESC
            LIMIT :limite
        """)
        try:
            with self.db_engine.connect() as conexion:
                return [dict(fila._mapping) for fila in conexion.execute(query, params)]
        except Exception as e:
            logger.error(f"❌ [DB Error] Error consultando consumo de IA: {e}")
            return []
