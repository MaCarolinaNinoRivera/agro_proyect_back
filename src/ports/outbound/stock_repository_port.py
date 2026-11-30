from abc import ABC, abstractmethod
from typing import List, Optional

from src.domain.inventory_entities import InventarioActual, InventarioDetalle

class StockRepositoryPort(ABC):
    @abstractmethod
    def guardar_inventario_actual(self, inventario: InventarioActual) -> InventarioActual: ...

    @abstractmethod
    def obtener_inventario_por_lote(self, lote_id: int) -> List[InventarioActual]: ...

    @abstractmethod
    def obtener_inventario_detallado_por_lote(self, lote_id: int) -> List[InventarioDetalle]: ...

    @abstractmethod
    def obtener_inventario_por_id(self, inventario_id: int) -> Optional[InventarioActual]: ...

    @abstractmethod
    def obtener_inventario_por_producto_y_lote(
        self, producto_id: int, lote_id: int
    ) -> Optional[InventarioActual]: ...

    @abstractmethod
    def actualizar_inventario_actual(self, inventario: InventarioActual) -> Optional[InventarioActual]: ...

    @abstractmethod
    def eliminar_inventario_actual(self, inventario_id: int) -> bool: ...

    @abstractmethod
    def marcar_conteo_de_foto(self, producto_id: int, lote_id: int) -> None:
        """La cantidad la puso la foto: queda por confirmar hasta que el campesino la ajuste."""
