from fastapi import APIRouter, Depends, Query, status, Response
from typing import Optional
from datetime import date

from src.adapters.outbound.database.postgres_analytics_repository import PostgresAnalyticsRepository
from src.adapters.outbound.database.postgres_inventory_repository import PostgresInventoryRepository
from src.adapters.outbound.database.postgres_model_usage_repository import PostgresModelUsageRepository
from src.adapters.outbound.market.sipsa_dane_adapter import SipsaDaneAdapter
from src.application.analytics_use_cases import AnalyticsUseCases
from src.application.model_usage_use_case import ModelUsageUseCases
from src.adapters.inbound.http.dependencies import (
    verificar_token_activo as get_current_user,
    get_market_price_adapter,
    requerir_roles,
    obtener_usuario_id_actual
)

router = APIRouter(prefix="/api/v1/analitica", tags=["Analitica e Inteligencia"])

def get_analytics_use_case(
    market_price_adapter: SipsaDaneAdapter = Depends(get_market_price_adapter),
) -> AnalyticsUseCases:
    inv_repo = PostgresInventoryRepository()
    analytics_repo = PostgresAnalyticsRepository(inv_repo.engine)
    model_usage_repo = PostgresModelUsageRepository(inv_repo.engine)
    return AnalyticsUseCases(
        analytics_repo=analytics_repo,
        inventory_repo=inv_repo,
        model_usage_repo=model_usage_repo,
        market_price_port=market_price_adapter,
    )

def get_model_usage_use_case() -> ModelUsageUseCases:
    inv_repo = PostgresInventoryRepository()
    analytics_repo = PostgresAnalyticsRepository(inv_repo.db_engine if hasattr(inv_repo, "db_engine") else inv_repo.engine)
    model_usage_repo = PostgresModelUsageRepository(analytics_repo.engine)
    return ModelUsageUseCases(model_usage_repo)

@router.post("/lotes/{lote_id}/calcular", status_code=status.HTTP_201_CREATED)
def ejecutar_analisis_lote(
    lote_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
    dias_ventana: int = Query(30, ge=1, le=365, description="Días de historial a analizar."),
    ciudad_sipsa_id: Optional[int] = Query(
        None,
        description="ID de la ciudad/municipio SIPSA registrado en analitica.ciudades_sipsa.",
    ),
):
    return use_case.generar_analisis_lote(
        lote_id=lote_id,
        usuario_id=usuario_id,
        dias_ventana=dias_ventana,
        ciudad_sipsa_id=ciudad_sipsa_id,
    )

@router.get("/ciudades-sipsa", status_code=status.HTTP_200_OK)
def listar_ciudades_sipsa(
    response: Response,
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
):
    """Obtiene el listado oficial de ciudades y municipios activos desde analitica.ciudades_sipsa."""
    return use_case.analytics_repo.obtener_ciudades_sipsa_activas()

@router.get("/lotes/{lote_id}/tendencias")
def listar_tendencias_lote(
    lote_id: int,
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
    usuario_id: str = Depends(obtener_usuario_id_actual),
):
    """Obtiene las últimas tendencias calculadas para los productos de un lote."""
    return use_case.obtener_tendencias(lote_id)

@router.get("/recomendaciones")
def listar_recomendaciones_usuario(
    solo_no_leidas: Optional[bool] = False,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
):
    """Obtiene el buzón de recomendaciones inteligentes del usuario autenticado."""
    return use_case.obtener_recomendaciones(usuario_id, solo_no_leidas)

@router.patch("/recomendaciones/{recomendacion_id}/leer", status_code=status.HTTP_200_OK)
def marcar_como_leida(
    recomendacion_id: int,
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
    current_user: dict = Depends(get_current_user)
):
    """Marca una recomendación inteligente como leída."""
    success = use_case.leer_recomendacion(recomendacion_id)
    if not success:
        return {"error": "Recomendación no encontrada"}
    return {"mensaje": "Recomendación marcada como leída"}

@router.patch("/recomendaciones/leer-todas", status_code=status.HTTP_200_OK)
def marcar_todas_como_leidas(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
):
    """Marca como leídas todas las recomendaciones pendientes del usuario."""
    return use_case.leer_todas_las_recomendaciones(usuario_id)

@router.patch("/recomendaciones/{recomendacion_id}/leer", status_code=status.HTTP_200_OK)
def marcar_como_leida(
    recomendacion_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
):
    return use_case.leer_recomendacion(recomendacion_id, usuario_id)  

@router.get("/ia-consumo", status_code=status.HTTP_200_OK)
def listar_consumo_ia(
    limite: int = 50,
    current_user: dict = Depends(requerir_roles(["ADMIN"])),
    use_case: ModelUsageUseCases = Depends(get_model_usage_use_case),
):
    """Obtiene el historial de auditoría y consumo de los modelos de IA (Gemini, etc.)."""
    return use_case.obtener_reporte_consumo(limite)

@router.get("/ia-consumo", status_code=status.HTTP_200_OK)
def listar_consumo_ia(
    limite: int = Query(5000, ge=1, le=5000),
    desde: Optional[date] = Query(None, description="AAAA-MM-DD"),
    hasta: Optional[date] = Query(None, description="AAAA-MM-DD"),
    _admin: dict = Depends(requerir_roles(["ADMIN"])),
    use_case: ModelUsageUseCases = Depends(get_model_usage_use_case),
):
    return use_case.obtener_reporte_consumo(limite, desde, hasta)

@router.get("/lotes/{lote_id}/grafica-tendencias", status_code=status.HTTP_200_OK)
def obtener_grafica_tendencias_lote(
    lote_id: int,
    use_case: AnalyticsUseCases = Depends(get_analytics_use_case),
    current_user: dict = Depends(get_current_user)
):
    """Obtiene los datos estructurados para las gráficas del frontend correspondientes a un lote."""
    return use_case.obtener_datos_grafica_tendencias(lote_id)
