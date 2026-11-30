from fastapi import Depends

from src.adapters.outbound.database.postgres_inventory_repository import PostgresInventoryRepository
from src.adapters.outbound.database.postgres_model_usage_repository import PostgresModelUsageRepository
from src.adapters.outbound.database.alertas_repository import PostgresAlertasRepository
from src.adapters.outbound.database.cuentas_repository import PostgresCuentasRepository
from src.adapters.outbound.database.gasto_repository import PostgresGastoRepository
from src.adapters.outbound.database.insumo_repository import PostgresInsumoRepository
from src.adapters.outbound.database.receta_repository import PostgresRecetaRepository
from src.adapters.outbound.database.siembra_repository import PostgresSiembraRepository
from src.application.batch_use_cases import BatchUseCases
from src.application.alertas_use_cases import AlertasUseCases
from src.application.costos_use_cases import GastoUseCases, InsumoUseCases, RecetaUseCases
from src.application.cuentas_use_cases import CuentasUseCases
from src.application.image_inventory_use_case import ImageInventoryUseCase
from src.application.movement_use_cases import MovementUseCases
from src.application.product_use_cases import ProductUseCases
from src.application.siembra_use_cases import SiembraUseCases
from src.application.stock_use_cases import StockUseCases

def get_repository() -> PostgresInventoryRepository:
    return PostgresInventoryRepository()

def get_product_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> ProductUseCases:
    return ProductUseCases(repo.productos)

def get_batch_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> BatchUseCases:
    return BatchUseCases(repo.lotes)

def get_stock_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> StockUseCases:
    return StockUseCases(repo.stock, repo.lotes, repo.productos)

def get_movement_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> MovementUseCases:
    """Con las siembras, una cosecha o una venta se anota sola a la siembra de su producto."""
    return MovementUseCases(
        repo.movimientos,
        repo.lotes,
        repo.productos,
        siembras=PostgresSiembraRepository(repo.engine),
        cuentas=PostgresCuentasRepository(repo.engine),
    )

def construir_caso_imagen(repo: PostgresInventoryRepository, modelo_vision) -> ImageInventoryUseCase:
    """El modelo de visión cambia según la ruta (Gemini, YOLO o Roboflow)."""
    return ImageInventoryUseCase(
        productos=repo.productos,
        lotes=repo.lotes,
        stock=repo.stock,
        movimientos=repo.movimientos,
        historial=repo.historial,
        modelo_vision=modelo_vision,
        consumo=PostgresModelUsageRepository(repo.engine),
    )

def get_insumo_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> InsumoUseCases:
    return InsumoUseCases(PostgresInsumoRepository(repo.engine))

def get_gasto_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> GastoUseCases:
    return GastoUseCases(
        PostgresGastoRepository(repo.engine),
        PostgresInsumoRepository(repo.engine),
        repo.productos,
        repo.lotes,
        siembras=PostgresSiembraRepository(repo.engine),
        cuentas=PostgresCuentasRepository(repo.engine),
    )

def get_cuentas_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> CuentasUseCases:
    return CuentasUseCases(PostgresCuentasRepository(repo.engine))

def precios_de_mis_productos(usuario_id: str) -> dict:
    """
    Las tarjetas de Panorama del usuario (precio de su central, historia y pronóstico), con
    27 semanas de historia: 26 para "lo de costumbre" y la actual. Es la misma instancia
    (en caché) que usa Panorama. Se importa aquí adentro para no crear importaciones circulares.
    """
    from src.adapters.inbound.http.visual_routes import get_visual_use_cases
    return get_visual_use_cases().mis_productos(usuario_id, 27)

def get_alertas_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> AlertasUseCases:
    siembras = SiembraUseCases(PostgresSiembraRepository(repo.engine), repo.productos, precios=precios_de_mis_productos)
    return AlertasUseCases(PostgresAlertasRepository(repo.engine), precios=precios_de_mis_productos, siembras=siembras)

def get_siembra_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> SiembraUseCases:
    return SiembraUseCases(PostgresSiembraRepository(repo.engine), repo.productos, precios=precios_de_mis_productos)

def get_receta_use_cases(repo: PostgresInventoryRepository = Depends(get_repository)) -> RecetaUseCases:
    return RecetaUseCases(
        PostgresRecetaRepository(repo.engine),
        PostgresInsumoRepository(repo.engine),
        repo.productos,
    )
