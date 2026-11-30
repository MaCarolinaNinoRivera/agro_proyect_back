from abc import ABC, abstractmethod
from typing import Optional

class MarketPricePort(ABC):
    """
    Puerto de salida para consultar precios de mercado de referencia
    (por ejemplo, precios mayoristas SIPSA-DANE).
    """

    @abstractmethod
    def obtener_contexto_precio(
        self,
        producto_nombre: str,
        ciudad: Optional[str] = None,
    ) -> dict:
        """
        Retorna un diccionario serializable a JSON con el contexto de precio
        del producto. Nunca debe lanzar excepciones: si el servicio falla,
        debe devolver estado_consulta distinto de "OK".
        """
        raise NotImplementedError
