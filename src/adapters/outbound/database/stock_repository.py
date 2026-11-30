from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.inventory_entities import InventarioActual, InventarioDetalle
from src.ports.outbound.stock_repository_port import StockRepositoryPort

_COLUMNAS = "id, producto_id, lote_id, cantidad_actual, umbral_minimo, actualizado_en"

_SQL_DETALLE_POR_LOTE = """
    SELECT
        ia.id, ia.producto_id,
        p.nombre, p.categoria, p.unidad_medida, p.descripcion,
        ia.lote_id, lf.nombre, lf.ubicacion_descripcion,
        ia.cantidad_actual, ia.umbral_minimo, ia.actualizado_en
    FROM inventario.inventario_actual ia
    INNER JOIN inventario.productos p ON ia.producto_id = p.id
    INNER JOIN inventario.lotes_finca lf ON ia.lote_id = lf.id
    WHERE ia.lote_id = :lote_id;
"""

def _a_inventario(fila) -> InventarioActual:
    return InventarioActual(
        id=fila[0],
        producto_id=fila[1],
        lote_id=fila[2],
        cantidad_actual=float(fila[3]),
        umbral_minimo=float(fila[4]),
        actualizado_en=fila[5],
    )

class PostgresStockRepository(StockRepositoryPort):
    """Tabla inventario.inventario_actual (stock de cada producto en cada lote)."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_inventario_actual(self, inventario: InventarioActual) -> InventarioActual:
        query = text("""
            INSERT INTO inventario.inventario_actual (producto_id, lote_id, cantidad_actual, umbral_minimo)
            VALUES (:producto_id, :lote_id, :cantidad_actual, :umbral_minimo)
            RETURNING id, actualizado_en;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "producto_id": inventario.producto_id,
                "lote_id": inventario.lote_id,
                "cantidad_actual": inventario.cantidad_actual,
                "umbral_minimo": inventario.umbral_minimo,
            }).fetchone()
        if fila:
            inventario.id = fila[0]
            inventario.actualizado_en = fila[1]
        return inventario

    def marcar_conteo_de_foto(self, producto_id: int, lote_id: int) -> None:
        """
        La cantidad de este producto en este lote la puso la foto: queda "por confirmar"
        hasta que el campesino la ajuste (la base la desmarca sola cuando cambia por otra vía).
        """
        with self.engine.begin() as conexion:
            conexion.execute(text("""
                UPDATE inventario.inventario_actual SET cantidad_de_foto = true
                WHERE producto_id = :producto_id AND lote_id = :lote_id;
            """), {"producto_id": producto_id, "lote_id": lote_id})

    def obtener_inventario_por_lote(self, lote_id: int) -> List[InventarioActual]:
        with self.engine.connect() as conexion:
            filas = conexion.execute(text(_SQL_DETALLE_POR_LOTE), {"lote_id": lote_id}).fetchall()
        return [
            InventarioActual(
                id=f[0],
                producto_id=f[1],
                lote_id=f[6],
                cantidad_actual=float(f[9]),
                umbral_minimo=float(f[10]),
                actualizado_en=f[11],
            )
            for f in filas
        ]

    def obtener_inventario_detallado_por_lote(self, lote_id: int) -> List[InventarioDetalle]:
        with self.engine.connect() as conexion:
            filas = conexion.execute(text(_SQL_DETALLE_POR_LOTE), {"lote_id": lote_id}).fetchall()
        return [
            InventarioDetalle(
                id=f[0],
                producto_id=f[1],
                producto_nombre=f[2],
                producto_categoria=f[3],
                unidad_medida=f[4],
                producto_descripcion=f[5],
                lote_id=f[6],
                lote_nombre=f[7],
                ubicacion_descripcion=f[8],
                cantidad_actual=float(f[9]),
                umbral_minimo=float(f[10]),
                actualizado_en=f[11],
            )
            for f in filas
        ]

    def obtener_inventario_por_id(self, inventario_id: int) -> Optional[InventarioActual]:
        query = text(f"SELECT {_COLUMNAS} FROM inventario.inventario_actual WHERE id = :id;")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": inventario_id}).fetchone()
        return _a_inventario(fila) if fila else None

    def obtener_inventario_por_producto_y_lote(
        self, producto_id: int, lote_id: int
    ) -> Optional[InventarioActual]:
        query = text(f"""
            SELECT {_COLUMNAS} FROM inventario.inventario_actual
            WHERE producto_id = :producto_id AND lote_id = :lote_id;
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"producto_id": producto_id, "lote_id": lote_id}).fetchone()
        return _a_inventario(fila) if fila else None

    def actualizar_inventario_actual(self, inventario: InventarioActual) -> Optional[InventarioActual]:
        query = text("""
            UPDATE inventario.inventario_actual
            SET cantidad_actual = :cantidad_actual,
                umbral_minimo = :umbral_minimo,
                actualizado_en = CURRENT_TIMESTAMP
            WHERE id = :id
            RETURNING actualizado_en;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "id": inventario.id,
                "cantidad_actual": inventario.cantidad_actual,
                "umbral_minimo": inventario.umbral_minimo,
            }).fetchone()
        if not fila:
            return None
        inventario.actualizado_en = fila[0]
        return inventario

    def eliminar_inventario_actual(self, inventario_id: int) -> bool:
        query = text("DELETE FROM inventario.inventario_actual WHERE id = :id;")
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"id": inventario_id}).rowcount > 0
