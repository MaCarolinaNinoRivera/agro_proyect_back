from abc import ABC, abstractmethod
from typing import List, Dict, Any
from src.domain.entities import Producto, InventarioActual, MovimientoInventario

class InventoryServicePort(ABC):
    
    @abstractmethod
    def registrar_nuevo_producto(self, nombre: str, categoria: str, unidad_medida: str, descripcion: str = None) -> Producto:
        pass

    @abstractmethod
    def consultar_stock_lote(self, lote_id: int) -> List[InventarioActual]:
        pass

    @abstractmethod
    def registrar_movimiento_stock(self, producto_id: int, lote_id: int, usuario_id: str, tipo_movimiento: str, cantidad: float, detalles: dict = None) -> MovimientoInventario:
        pass

    @abstractmethod
    def procesar_imagen_yolo(self, image_path: str, lote_id: int, usuario_id: str) -> Dict[str, Any]:
        pass
