from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.inventory_entities import LoteFinca
from src.ports.outbound.batch_repository_port import BatchRepositoryPort

_COLUMNAS = "id, nombre, ubicacion_descripcion, usuario_id"

def _a_lote(fila) -> LoteFinca:
    return LoteFinca(
        id=fila[0],
        nombre=fila[1],
        ubicacion_descripcion=fila[2],
        usuario_id=str(fila[3]) if fila[3] else None,
    )

def _filtro_dueno(usuario_id: Optional[str]) -> tuple[str, dict]:
    if not usuario_id:
        return "", {}
    return " AND usuario_id = :usuario_id", {"usuario_id": usuario_id}

class PostgresBatchRepository(BatchRepositoryPort):
    """Tabla inventario.lotes_finca (cada lote pertenece a un usuario)."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_lote_finca(self, lote: LoteFinca) -> LoteFinca:
        query = text("""
            INSERT INTO inventario.lotes_finca (usuario_id, nombre, ubicacion_descripcion)
            VALUES (:usuario_id, :nombre, :ubicacion_descripcion)
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "usuario_id": lote.usuario_id,
                "nombre": lote.nombre,
                "ubicacion_descripcion": lote.ubicacion_descripcion,
            }).fetchone()
        if fila:
            lote.id = fila[0]
        return lote

    def obtener_todos_los_lotes_finca(self, usuario_id: Optional[str] = None) -> List[LoteFinca]:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"SELECT {_COLUMNAS} FROM inventario.lotes_finca WHERE TRUE{filtro} ORDER BY nombre;")
        with self.engine.connect() as conexion:
            return [_a_lote(f) for f in conexion.execute(query, params)]

    def obtener_lote_finca_por_id(self, lote_id: int, usuario_id: Optional[str] = None) -> Optional[LoteFinca]:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"SELECT {_COLUMNAS} FROM inventario.lotes_finca WHERE id = :id{filtro};")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": lote_id, **params}).fetchone()
        return _a_lote(fila) if fila else None

    def actualizar_lote_finca(self, lote: LoteFinca) -> Optional[LoteFinca]:
        filtro, params = _filtro_dueno(lote.usuario_id)
        query = text(f"""
            UPDATE inventario.lotes_finca
            SET nombre = :nombre, ubicacion_descripcion = :ubicacion_descripcion
            WHERE id = :id{filtro}
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "id": lote.id,
                "nombre": lote.nombre,
                "ubicacion_descripcion": lote.ubicacion_descripcion,
                **params,
            }).fetchone()
        return lote if fila else None

    def eliminar_lote_finca(self, lote_id: int, usuario_id: Optional[str] = None) -> bool:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"DELETE FROM inventario.lotes_finca WHERE id = :id{filtro};")
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"id": lote_id, **params}).rowcount > 0
