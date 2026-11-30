from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional

class ModelUsageRepositoryPort(ABC):
    
    @abstractmethod
    def registrar_consumo(
        self, 
        operacion: str, 
        modelo: str, 
        proveedor: str, 
        prompt_tokens: int = 0, 
        output_tokens: int = 0, 
        llamadas_api: int = 1, 
        duracion_segundos: float = 0.0, 
        metadata: Optional[Dict[Any, Any]] = None
    ) -> None:
        pass

    @abstractmethod
    def obtener_reporte_consumo(self, limite: int = 50) -> List[Dict[Any, Any]]:
        pass
