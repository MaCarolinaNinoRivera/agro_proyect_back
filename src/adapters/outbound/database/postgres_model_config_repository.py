from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

class PostgresModelConfigRepository:
    """Tabla auditores.configuracion_modelo."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def get_config_by_code(self, code: str) -> dict:
        """Parámetros del modelo de IA activo con ese código."""
        query = text("""
            SELECT proveedor, nombre_modelo, parametros_extra
            FROM auditores.configuracion_modelo
            WHERE codigo = :code AND esta_activo = true;
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"code": code}).fetchone()

        if not fila:
            raise ValueError(f"No se encontró una configuración activa de IA con el código: {code}")

        return {
            "provider": fila[0],
            "model_name": fila[1],
            "extra_params": fila[2] or {},
        }
