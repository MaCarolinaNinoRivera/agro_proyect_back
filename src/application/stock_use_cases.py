from typing import Any, Dict, Optional

from src.application.batch_use_cases import BatchUseCases
from src.application.errors import OperacionFallida, RecursoNoEncontrado
from src.application.product_use_cases import ProductUseCases
from src.domain.inventory_entities import InventarioActual
from src.ports.outbound.batch_repository_port import BatchRepositoryPort
from src.ports.outbound.product_repository_port import ProductRepositoryPort
from src.ports.outbound.stock_repository_port import StockRepositoryPort

class StockUseCases:
    """
    Inventario actual: cuánto hay de cada producto en cada lote.
    El inventario pertenece al dueño del lote.
    """

    def __init__(
        self,
        stock: StockRepositoryPort,
        lotes: BatchRepositoryPort,
        productos: Optional[ProductRepositoryPort] = None,
    ):
        self.stock = stock
        self._lotes = BatchUseCases(lotes)
        self._productos = ProductUseCases(productos) if productos else None

    def crear_inventario_actual(
        self,
        producto_id: int,
        lote_id: int,
        cantidad_actual: float,
        umbral_minimo: float,
        usuario_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        if self._productos:
            self._productos.obtener_producto_por_id(producto_id, usuario_id)

        inventario = InventarioActual(
            id=None,
            producto_id=producto_id,
            lote_id=lote_id,
            cantidad_actual=cantidad_actual,
            umbral_minimo=umbral_minimo,
        )
        return {
            "mensaje": "Inventario registrado con éxito",
            "inventario": self.stock.guardar_inventario_actual(inventario),
        }

    def obtener_inventario(self, lote_id: int, usuario_id: Optional[str] = None) -> Dict[str, Any]:
        self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        return {"lote_id": lote_id, "inventario": self.stock.obtener_inventario_detallado_por_lote(lote_id)}

    def obtener_inventario_item_por_id(self, inventario_id: int, usuario_id: Optional[str] = None) -> InventarioActual:
        inventario = self.stock.obtener_inventario_por_id(inventario_id)
        if not inventario:
            raise RecursoNoEncontrado("Registro de inventario no encontrado")
        if usuario_id:
            try:
                self._lotes.obtener_lote_finca_por_id(inventario.lote_id, usuario_id)
            except RecursoNoEncontrado:
                raise RecursoNoEncontrado("Registro de inventario no encontrado") from None
        return inventario

    def actualizar_inventario_actual(
        self, inventario_id: int, cantidad_actual: float, umbral_minimo: float, usuario_id: Optional[str] = None
    ) -> InventarioActual:
        existente = self.obtener_inventario_item_por_id(inventario_id, usuario_id)
        inventario = InventarioActual(
            id=inventario_id,
            producto_id=existente.producto_id,
            lote_id=existente.lote_id,
            cantidad_actual=cantidad_actual,
            umbral_minimo=umbral_minimo,
        )
        return self.stock.actualizar_inventario_actual(inventario)

    def eliminar_inventario_actual(self, inventario_id: int, usuario_id: Optional[str] = None) -> dict:
        self.obtener_inventario_item_por_id(inventario_id, usuario_id)
        if not self.stock.eliminar_inventario_actual(inventario_id):
            raise OperacionFallida("No se pudo eliminar el registro de inventario")
        return {"mensaje": "Registro de inventario eliminado con éxito"}
