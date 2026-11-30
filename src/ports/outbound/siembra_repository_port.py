from abc import ABC, abstractmethod
from datetime import date
from typing import List, Optional

from src.domain.siembras_entities import Siembra

class SiembraRepositoryPort(ABC):
    """Tabla inventario.siembras. Una siembra pertenece a un usuario."""

    @abstractmethod
    def guardar(self, siembra: Siembra) -> Siembra: ...

    @abstractmethod
    def obtener(self, siembra_id: int, usuario_id: str) -> Optional[Siembra]: ...

    @abstractmethod
    def listar(
        self,
        usuario_id: str,
        estado: Optional[str] = None,
        producto_id: Optional[int] = None,
    ) -> List[Siembra]: ...

    @abstractmethod
    def actualizar(self, siembra: Siembra) -> Optional[Siembra]:
        """Guarda fecha de siembra, terreno, estado, fecha de cierre y notas. El producto no cambia."""

    @abstractmethod
    def eliminar(self, siembra_id: int, usuario_id: str) -> bool:
        """Lanza SiembraConRegistros si algún gasto o movimiento la apunta."""

    @abstractmethod
    def inferir_para_movimiento(
        self, usuario_id: str, producto_id: int, motivo: str, en_fecha: date
    ) -> Optional[int]:
        """La siembra a la que pertenece una cosecha o una venta de ese producto, si hay una."""

    @abstractmethod
    def stock_y_peso(self, producto_id: int, usuario_id: str) -> tuple:
        """(cantidad confirmada en todos los lotes, peso de una unidad en kg)."""

    @abstractmethod
    def registros(self, siembra_id: int, usuario_id: str) -> dict:
        """{'gastos': [...], 'movimientos': [...]} vigentes (sin anulados) de la siembra."""
