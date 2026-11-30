from abc import ABC, abstractmethod
from typing import List, Optional

from src.domain.inventory_entities import Producto

class ProductRepositoryPort(ABC):
    """usuario_id=None significa "sin filtrar por dueño" (uso interno)."""

    @abstractmethod
    def guardar_producto(self, producto: Producto) -> Producto: ...

    @abstractmethod
    def obtener_todos_los_productos(self, usuario_id: Optional[str] = None) -> List[Producto]: ...

    @abstractmethod
    def obtener_producto_por_id(self, producto_id: int, usuario_id: Optional[str] = None) -> Optional[Producto]: ...

    @abstractmethod
    def obtener_producto_por_nombre(self, nombre: str, usuario_id: Optional[str] = None) -> Optional[Producto]: ...

    @abstractmethod
    def actualizar_producto(self, producto: Producto) -> Optional[Producto]: ...

    @abstractmethod
    def eliminar_producto(self, producto_id: int, usuario_id: Optional[str] = None) -> bool: ...

    @abstractmethod
    def fusionar_productos(self, origen_id: int, destino_id: int, usuario_id: str) -> dict:
        """
        Pasa todo lo del producto 'origen' (stock, movimientos, gastos, receta) al 'destino'
        y elimina el origen, en una sola transacción. Devuelve un resumen de lo movido.
        """
