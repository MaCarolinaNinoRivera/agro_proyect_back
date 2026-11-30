from typing import Optional

from src.application.batch_use_cases import BatchUseCases
from src.application.image_inventory_use_case import ImageInventoryUseCase
from src.application.movement_use_cases import MovementUseCases
from src.application.product_use_cases import ProductUseCases
from src.application.stock_use_cases import StockUseCases
from src.ports.outbound.vision_model_port import VisionModelPort

class InventoryUseCases:
    def __init__(self, repository, vision_model: Optional[VisionModelPort] = None, consumo=None):
        self.productos = ProductUseCases(repository)
        self.lotes = BatchUseCases(repository)
        self.stock = StockUseCases(repository, repository)
        self.movimientos = MovementUseCases(repository, repository)
        self.imagenes = (
            ImageInventoryUseCase(
                productos=repository,
                lotes=repository,
                stock=repository,
                movimientos=repository,
                historial=repository,
                modelo_vision=vision_model,
                consumo=consumo,
            )
            if vision_model
            else None
        )

    def __getattr__(self, nombre: str):
        """Reenvía cada método al caso de uso que lo implementa."""
        casos = [self.__dict__.get(c) for c in ("productos", "lotes", "stock", "movimientos", "imagenes")]
        for caso in casos:
            if caso is not None and hasattr(caso, nombre):
                return getattr(caso, nombre)
        raise AttributeError(f"InventoryUseCases no tiene '{nombre}'")
