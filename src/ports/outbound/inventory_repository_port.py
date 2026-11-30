from abc import ABC, abstractmethod
from datetime import date
from typing import List, Optional
from src.domain.inventory_entities import Producto, InventarioActual, InventarioDetalle, MovimientoInventario, LoteFinca

class InventoryRepositoryPort(ABC):
    @abstractmethod
    def guardar_producto(self, producto: Producto) -> Producto:
        raise NotImplementedError

    @abstractmethod
    def obtener_todos_los_productos(self) -> List[Producto]:
        raise NotImplementedError

    @abstractmethod
    def obtener_producto_por_id(self, producto_id: int) -> Optional[Producto]:
        raise NotImplementedError

    @abstractmethod
    def obtener_producto_por_nombre(self, nombre: str) -> Optional[Producto]:
        raise NotImplementedError

    @abstractmethod
    def actualizar_producto(self, producto: Producto) -> Optional[Producto]:
        raise NotImplementedError

    @abstractmethod
    def eliminar_producto(self, producto_id: int) -> bool:
        raise NotImplementedError

    @abstractmethod
    def guardar_lote_finca(self, lote: LoteFinca) -> LoteFinca:
        raise NotImplementedError

    @abstractmethod
    def obtener_todos_los_lotes_finca(self) -> List[LoteFinca]:
        raise NotImplementedError

    @abstractmethod
    def obtener_lote_finca_por_id(self, lote_id: int) -> Optional[LoteFinca]:
        raise NotImplementedError

    @abstractmethod
    def actualizar_lote_finca(self, lote: LoteFinca) -> Optional[LoteFinca]:
        raise NotImplementedError

    @abstractmethod
    def eliminar_lote_finca(self, lote_id: int) -> bool:
        raise NotImplementedError

    @abstractmethod
    def guardar_inventario_actual(self, inventario: InventarioActual) -> InventarioActual:
        raise NotImplementedErro

    @abstractmethod
    def obtener_inventario_por_lote(self, lote_id: int) -> List[InventarioActual]:
        raise NotImplementedError

    @abstractmethod
    def obtener_inventario_por_id(self, inventario_id: int) -> Optional[InventarioActual]:
        raise NotImplementedError

    @abstractmethod
    def obtener_inventario_por_producto_y_lote(self, producto_id: int, lote_id: int) -> Optional[InventarioActual]:
        raise NotImplementedError

    @abstractmethod
    def actualizar_inventario_actual(self, inventario: InventarioActual) -> Optional[InventarioActual]:
        raise NotImplementedError

    @abstractmethod
    def eliminar_inventario_actual(self, inventario_id: int) -> bool:
        raise NotImplementedError

    @abstractmethod
    def registrar_movimiento(self, movimiento: MovimientoInventario) -> MovimientoInventario:
        raise NotImplementedError

    @abstractmethod
    def obtener_todos_los_movimientos(self) -> List[MovimientoInventario]:
        raise NotImplementedError

    @abstractmethod
    def obtener_movimiento_por_id(self, movimiento_id: int) -> Optional[MovimientoInventario]:
        raise NotImplementedError

    @abstractmethod
    def obtener_movimientos_por_lote(self, lote_id: int) -> List[MovimientoInventario]:
        raise NotImplementedError

    @abstractmethod
    def obtener_movimientos_por_lote_desde(self, lote_id: int, desde: date) -> List[MovimientoInventario]:
        raise NotImplementedError

    @abstractmethod
    def guardar_historial_deteccion(self, lote_id: int,  usuario_id: str, imagen_url: Optional[str], metadata: dict, modelo_origen: str,) -> int:
        raise NotImplementedError

    @abstractmethod
    def obtener_inventario_detallado_por_lote(self, lote_id: int) -> List[InventarioDetalle]:
        raise NotImplementedError
