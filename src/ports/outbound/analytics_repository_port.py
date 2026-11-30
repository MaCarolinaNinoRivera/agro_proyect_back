from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any
from src.domain.analytics_entities import TendenciaProducto, RecomendacionInteligente

class AnalyticsRepositoryPort(ABC):

    @abstractmethod
    def guardar_tendencia(self, tendencia: TendenciaProducto) -> TendenciaProducto:
        pass

    @abstractmethod
    def obtener_ultimas_tendencias_por_lote(self, lote_id: int) -> List[TendenciaProducto]:
        pass

    @abstractmethod
    def guardar_recomendacion(self, recomendacion: RecomendacionInteligente) -> RecomendacionInteligente:
        pass

    @abstractmethod
    def obtener_recomendaciones_por_usuario(self, usuario_id: str, solo_no_leidas: bool = False) -> List[RecomendacionInteligente]:
        pass

    @abstractmethod
    def marcar_recomendacion_como_leida(self, recomendacion_id: int) -> bool:
        pass

    @abstractmethod
    def obtener_configuracion_modelo(self, codigo: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    def registrar_telemetria_ia(self, operacion: str, modelo: str, prompt_tokens: int, output_tokens: int, duracion: float, metadata: dict) -> None:
        pass
