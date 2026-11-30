from datetime import date
from typing import List, Optional

from sqlalchemy.engine import Engine

from src.adapters.outbound.database.batch_repository import PostgresBatchRepository
from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.detection_history_repository import (
    PostgresDetectionHistoryRepository,
)
from src.adapters.outbound.database.movement_repository import PostgresMovementRepository
from src.adapters.outbound.database.product_repository import PostgresProductRepository
from src.adapters.outbound.database.stock_repository import PostgresStockRepository
from src.domain.inventory_entities import (
    InventarioActual,
    InventarioDetalle,
    LoteFinca,
    MovimientoInventario,
    Producto,
)
from src.ports.outbound.inventory_repository_port import InventoryRepositoryPort

class PostgresInventoryRepository(InventoryRepositoryPort):
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()
        self.productos = PostgresProductRepository(self.engine)
        self.lotes = PostgresBatchRepository(self.engine)
        self.stock = PostgresStockRepository(self.engine)
        self.movimientos = PostgresMovementRepository(self.engine)
        self.historial = PostgresDetectionHistoryRepository(self.engine)

    def guardar_producto(self, producto: Producto) -> Producto:
        return self.productos.guardar_producto(producto)

    def obtener_todos_los_productos(self, usuario_id: Optional[str] = None) -> List[Producto]:
        return self.productos.obtener_todos_los_productos(usuario_id)

    def obtener_producto_por_id(self, producto_id: int, usuario_id: Optional[str] = None) -> Optional[Producto]:
        return self.productos.obtener_producto_por_id(producto_id, usuario_id)

    def obtener_producto_por_nombre(self, nombre: str, usuario_id: Optional[str] = None) -> Optional[Producto]:
        return self.productos.obtener_producto_por_nombre(nombre, usuario_id)

    def actualizar_producto(self, producto: Producto) -> Optional[Producto]:
        return self.productos.actualizar_producto(producto)

    def fusionar_productos(self, origen_id: int, destino_id: int, usuario_id: str) -> dict:
        return self.productos.fusionar_productos(origen_id, destino_id, usuario_id)

    def eliminar_producto(self, producto_id: int, usuario_id: Optional[str] = None) -> bool:
        return self.productos.eliminar_producto(producto_id, usuario_id)

    def guardar_lote_finca(self, lote: LoteFinca) -> LoteFinca:
        return self.lotes.guardar_lote_finca(lote)

    def obtener_todos_los_lotes_finca(self, usuario_id: Optional[str] = None) -> List[LoteFinca]:
        return self.lotes.obtener_todos_los_lotes_finca(usuario_id)

    def obtener_lote_finca_por_id(self, lote_id: int, usuario_id: Optional[str] = None) -> Optional[LoteFinca]:
        return self.lotes.obtener_lote_finca_por_id(lote_id, usuario_id)

    def actualizar_lote_finca(self, lote: LoteFinca) -> Optional[LoteFinca]:
        return self.lotes.actualizar_lote_finca(lote)

    def eliminar_lote_finca(self, lote_id: int, usuario_id: Optional[str] = None) -> bool:
        return self.lotes.eliminar_lote_finca(lote_id, usuario_id)

    def guardar_inventario_actual(self, inventario: InventarioActual) -> InventarioActual:
        return self.stock.guardar_inventario_actual(inventario)

    def obtener_inventario_por_lote(self, lote_id: int) -> List[InventarioActual]:
        return self.stock.obtener_inventario_por_lote(lote_id)

    def obtener_inventario_detallado_por_lote(self, lote_id: int) -> List[InventarioDetalle]:
        return self.stock.obtener_inventario_detallado_por_lote(lote_id)

    def obtener_inventario_por_id(self, inventario_id: int) -> Optional[InventarioActual]:
        return self.stock.obtener_inventario_por_id(inventario_id)

    def obtener_inventario_por_producto_y_lote(
        self, producto_id: int, lote_id: int
    ) -> Optional[InventarioActual]:
        return self.stock.obtener_inventario_por_producto_y_lote(producto_id, lote_id)

    def actualizar_inventario_actual(self, inventario: InventarioActual) -> Optional[InventarioActual]:
        return self.stock.actualizar_inventario_actual(inventario)

    def eliminar_inventario_actual(self, inventario_id: int) -> bool:
        return self.stock.eliminar_inventario_actual(inventario_id)

    def registrar_movimiento(self, movimiento: MovimientoInventario) -> MovimientoInventario:
        return self.movimientos.registrar_movimiento(movimiento)

    def registrar_y_aplicar_al_stock(self, movimiento, delta: float):
        return self.movimientos.registrar_y_aplicar_al_stock(movimiento, delta)

    def buscar_movimientos(self, *args, **kwargs) -> dict:
        return self.movimientos.buscar_movimientos(*args, **kwargs)

    def obtener_todos_los_movimientos(self, usuario_id: Optional[str] = None) -> list:
        return self.movimientos.obtener_todos_los_movimientos(usuario_id)

    def obtener_movimiento_por_id(self, movimiento_id: int, usuario_id: Optional[str] = None) -> Optional[dict]:
        return self.movimientos.obtener_movimiento_por_id(movimiento_id, usuario_id)

    def obtener_movimientos_por_lote(self, lote_id: int) -> list:
        return self.movimientos.obtener_movimientos_por_lote(lote_id)

    def obtener_movimientos_por_lote_desde(self, lote_id: int, desde: date) -> List[MovimientoInventario]:
        return self.movimientos.obtener_movimientos_por_lote_desde(lote_id, desde)

    def actualizar_movimiento(
        self,
        movimiento_id: int,
        motivo_movimiento: Optional[str] = None,
        detalles: Optional[dict] = None,
    ) -> Optional[MovimientoInventario]:
        return self.movimientos.actualizar_movimiento(movimiento_id, motivo_movimiento, detalles)

    def guardar_historial_deteccion(
        self,
        lote_id: int,
        usuario_id: str,
        imagen_url: str,
        metadata: dict,
        modelo_origen: Optional[str] = None,
    ) -> Optional[int]:
        return self.historial.guardar_historial_deteccion(
            lote_id, usuario_id, imagen_url, metadata, modelo_origen
        )
