from abc import ABC, abstractmethod
from typing import List, Dict, Any

class VisionModelPort(ABC):
    
    @abstractmethod
    def detectar_objetos(self, image_path: str) -> List[Dict[str, Any]]:
        """Analiza una imagen y retorna los elementos detectados con su confianza y coordenadas."""
        pass
