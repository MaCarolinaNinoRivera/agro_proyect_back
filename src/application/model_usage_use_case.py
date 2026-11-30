from typing import Any, Dict, List

from src.application.errors import DatosInvalidos
from src.ports.outbound.model_usage_repository_port import ModelUsageRepositoryPort
from src.core.settings import get_config

_config = get_config()
LIMITE_MAXIMO = int(getattr(_config, "LIMITE_MAXIMO", 500))

class ModelUsageUseCases:
    def __init__(self, model_usage_repo: ModelUsageRepositoryPort):
        self.model_usage_repo = model_usage_repo

    def obtener_reporte_consumo(self, limite: int = 50) -> List[Dict[Any, Any]]:
        """Reporte de consumo y costos de IA (los más recientes primero)."""
        if limite <= 0 or limite > LIMITE_MAXIMO:
            raise DatosInvalidos(f"El límite debe estar entre 1 y {LIMITE_MAXIMO}.")
        return self.model_usage_repo.obtener_reporte_consumo(limite=limite)
