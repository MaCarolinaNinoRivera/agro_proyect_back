from abc import ABC, abstractmethod
from datetime import date
from typing import List, Optional

from src.domain.costos_entities import Gasto, Insumo, RecetaCultivo
from src.domain.cuentas_entities import FiadoNuevo

class InsumoRepositoryPort(ABC):
    @abstractmethod
    def guardar(self, insumo: Insumo) -> Insumo: ...

    @abstractmethod
    def listar(self, usuario_id: str, incluir_inactivos: bool = False) -> List[Insumo]: ...

    @abstractmethod
    def obtener(self, insumo_id: int, usuario_id: Optional[str] = None) -> Optional[Insumo]: ...

    @abstractmethod
    def obtener_por_nombre(self, nombre: str, usuario_id: str) -> Optional[Insumo]: ...

    @abstractmethod
    def actualizar(self, insumo: Insumo) -> Optional[Insumo]: ...

    @abstractmethod
    def desactivar(self, insumo_id: int, usuario_id: str) -> bool: ...

class GastoRepositoryPort(ABC):
    """Los gastos no se borran: se anulan."""

    @abstractmethod
    def guardar(self, gasto: Gasto) -> Gasto: ...

    @abstractmethod
    def guardar_varios(
        self, gastos: List[Gasto], fiado: Optional[FiadoNuevo] = None, persona_id: Optional[int] = None
    ) -> List[Gasto]:
        """Varios gastos (y su fiado, si quedó debiendo) en una sola transacción."""

    @abstractmethod
    def listar(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        producto_id: Optional[int] = None,
        desde: Optional[date] = None,
        hasta: Optional[date] = None,
        siembra_id: Optional[int] = None,
        incluir_anulados: bool = False,
    ) -> List[dict]: ...

    @abstractmethod
    def obtener(self, gasto_id: int, usuario_id: str) -> Optional[Gasto]:
        """Incluye anulados."""

    @abstractmethod
    def actualizar(self, gasto: Gasto) -> Optional[Gasto]:
        """Devuelve None si no existe o está anulado."""

    @abstractmethod
    def anular(self, gasto_id: int, usuario_id: str, motivo: str) -> Optional[Gasto]:
        """None si no existe; lanza YaAnulado si ya estaba anulado y FiadoConPagos si su fiado tiene abonos."""

    @abstractmethod
    def resumen(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        producto_id: Optional[int] = None,
        desde: Optional[date] = None,
        hasta: Optional[date] = None,
        siembra_id: Optional[int] = None,
        incluir_casa: bool = False,
    ) -> List[dict]:
        """Total por categoría, sin anulados. Sin 'CASA' salvo que se pida."""

class RecetaRepositoryPort(ABC):
    @abstractmethod
    def obtener_por_producto(self, producto_id: int, usuario_id: str) -> Optional[RecetaCultivo]: ...

    @abstractmethod
    def guardar(self, receta: RecetaCultivo) -> RecetaCultivo:
        """Crea o reemplaza la receta completa (encabezado y líneas) en una transacción."""

    @abstractmethod
    def eliminar_por_producto(self, producto_id: int, usuario_id: str) -> bool: ...
