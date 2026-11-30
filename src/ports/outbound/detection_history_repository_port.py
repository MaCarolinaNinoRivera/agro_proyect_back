from abc import ABC, abstractmethod
from typing import Optional

class DetectionHistoryRepositoryPort(ABC):
    @abstractmethod
    def guardar_historial_deteccion(
        self,
        lote_id: int,
        usuario_id: str,
        imagen_url: str,
        metadata: dict,
        modelo_origen: Optional[str] = None,
    ) -> Optional[int]: ...

    @abstractmethod
    def obtener_historial(self, historial_id: int, usuario_id: str) -> Optional[dict]:
        """{id, lote_id, usuario_id, metadata} del análisis, solo si es de ese usuario."""

    @abstractmethod
    def actualizar_metadata(self, historial_id: int, metadata: dict) -> None: ...
