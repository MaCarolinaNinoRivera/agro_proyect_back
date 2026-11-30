from abc import ABC, abstractmethod
from typing import List, Optional

from src.domain.inventory_entities import LoteFinca

class BatchRepositoryPort(ABC):
    """usuario_id=None significa "sin filtrar por dueño" (uso interno)."""

    @abstractmethod
    def guardar_lote_finca(self, lote: LoteFinca) -> LoteFinca: ...

    @abstractmethod
    def obtener_todos_los_lotes_finca(self, usuario_id: Optional[str] = None) -> List[LoteFinca]: ...

    @abstractmethod
    def obtener_lote_finca_por_id(self, lote_id: int, usuario_id: Optional[str] = None) -> Optional[LoteFinca]: ...

    @abstractmethod
    def actualizar_lote_finca(self, lote: LoteFinca) -> Optional[LoteFinca]: ...

    @abstractmethod
    def eliminar_lote_finca(self, lote_id: int, usuario_id: Optional[str] = None) -> bool: ...
