import json
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.ports.outbound.detection_history_repository_port import DetectionHistoryRepositoryPort

class PostgresDetectionHistoryRepository(DetectionHistoryRepositoryPort):
    """Tabla inventario.historial_detecciones_ia."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_historial_deteccion(
        self,
        lote_id: int,
        usuario_id: str,
        imagen_url: str,
        metadata: dict,
        modelo_origen: Optional[str] = None,
    ) -> Optional[int]:
        query = text("""
            INSERT INTO inventario.historial_detecciones_ia
                (lote_id, usuario_id, imagen_url, modelo_origen, metadata)
            VALUES (:lote_id, :usuario_id, :imagen_url, :modelo_origen, :metadata)
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "lote_id": lote_id,
                "usuario_id": usuario_id,
                "imagen_url": imagen_url,
                "modelo_origen": modelo_origen,
                "metadata": json.dumps(metadata),
            }).fetchone()
        return fila[0] if fila else None

    def obtener_historial(self, historial_id: int, usuario_id: str) -> Optional[dict]:
        query = text("""
            SELECT id, lote_id, usuario_id, metadata
            FROM inventario.historial_detecciones_ia
            WHERE id = :id AND usuario_id = :usuario_id
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": historial_id, "usuario_id": usuario_id}).fetchone()
        if not fila:
            return None
        metadata = fila[3]
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        return {"id": fila[0], "lote_id": fila[1], "usuario_id": str(fila[2]), "metadata": metadata or {}}

    def actualizar_metadata(self, historial_id: int, metadata: dict) -> None:
        query = text("""
            UPDATE inventario.historial_detecciones_ia
            SET metadata = CAST(:metadata AS jsonb)
            WHERE id = :id
        """)
        with self.engine.begin() as conexion:
            conexion.execute(query, {"id": historial_id, "metadata": json.dumps(metadata, ensure_ascii=False)})
