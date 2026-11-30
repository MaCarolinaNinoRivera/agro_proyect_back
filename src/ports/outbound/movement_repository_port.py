from abc import ABC, abstractmethod
from datetime import date
from typing import List, Optional

from src.domain.cuentas_entities import FiadoNuevo
from src.domain.inventory_entities import MovimientoInventario

class MovementRepositoryPort(ABC):
    """Los movimientos no se borran: se anulan, y anular deshace su efecto en el inventario."""

    @abstractmethod
    def registrar_movimiento(self, movimiento: MovimientoInventario) -> MovimientoInventario: ...

    @abstractmethod
    def registrar_y_aplicar_al_stock(
        self,
        movimiento: MovimientoInventario,
        delta: float,
        fiado: Optional[FiadoNuevo] = None,
        persona_id: Optional[int] = None,
    ) -> tuple[MovimientoInventario, float]:
        """
        Registra el movimiento, suma 'delta' al inventario del lote y, si es una venta fiada,
        crea su fiado: todo en UNA transacción. Devuelve (movimiento, stock_nuevo).
        Lanza StockInsuficiente si quedaría negativo.
        """

    @abstractmethod
    def anular_y_revertir_stock(
        self, movimiento_id: int, anulado_por: str, motivo: str, delta: float
    ) -> tuple[MovimientoInventario, float]:
        """
        Anula el movimiento y suma 'delta' (lo contrario de su efecto) al inventario, en UNA
        transacción; si era una venta fiada sin abonos, anula también su fiado.
        Lanza YaAnulado, StockInsuficiente o FiadoConPagos.
        """

    @abstractmethod
    def buscar_movimientos(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        tipo: Optional[str] = None,
        por_clasificar: bool = False,
        limite: int = 50,
        cursor: Optional[str] = None,
        siembra_id: Optional[int] = None,
        incluir_anulados: bool = False,
    ) -> dict:
        """Una página de movimientos: {items, hay_mas, siguiente_cursor[, total, por_clasificar]}."""

    @abstractmethod
    def obtener_todos_los_movimientos(
        self, usuario_id: Optional[str] = None, incluir_anulados: bool = False
    ) -> list: ...

    @abstractmethod
    def obtener_movimiento_por_id(self, movimiento_id: int, usuario_id: Optional[str] = None) -> Optional[dict]:
        """Incluye anulados."""

    @abstractmethod
    def obtener_movimientos_por_lote(self, lote_id: int, incluir_anulados: bool = False) -> list: ...

    @abstractmethod
    def obtener_movimientos_por_lote_desde(self, lote_id: int, desde: date) -> List[MovimientoInventario]:
        """Para análisis: nunca incluye anulados."""

    @abstractmethod
    def marcar_corregidos_por_historial(self, historial_id: int, producto_ids: List[int]) -> int:
        """Marca como corrección los movimientos que generó un análisis de IA para esos productos."""

    @abstractmethod
    def actualizar_movimiento(
        self,
        movimiento_id: int,
        motivo_movimiento: Optional[str] = None,
        detalles: Optional[dict] = None,
        precio_unitario: Optional[float] = None,
        actualizar_precio: bool = False,
        siembra_id: Optional[int] = None,
        actualizar_siembra: bool = False,
    ) -> Optional[MovimientoInventario]: ...
