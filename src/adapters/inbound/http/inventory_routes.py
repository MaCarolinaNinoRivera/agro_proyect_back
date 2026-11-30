"""Rutas del inventario actual por lote y del análisis de imágenes."""

from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from pydantic import BaseModel, Field

from src.adapters.inbound.http.dependencies import (
    obtener_usuario_id_actual,
    verificar_token_activo as get_current_user,
)
from src.adapters.inbound.http.dtos.inventory_dto import (
    InventarioActualCreate,
    InventarioActualUpdate,
)
from src.adapters.inbound.http.inventory_deps import get_stock_use_cases, construir_caso_imagen, get_repository
from src.adapters.outbound.ai.gemini_vision_adapter import GeminiVisionAdapter
# YOLO y Roboflow se importan DENTRO de sus rutas, solo si alguien las usa: YOLO carga PyTorch,
# que trae su propia copia de OpenMP y choca con la de LightGBM (modelo de pronóstico). En Mac
# eso cierra el proceso ("OMP: Error #15") y en cualquier sistema ocupa cientos de MB sin uso.
from src.adapters.outbound.database.postgres_inventory_repository import PostgresInventoryRepository
from src.application.stock_use_cases import StockUseCases

router = APIRouter(prefix="/api/v1", tags=["Inventario"])


# --------------------------------------------------------------------------- #
# Inventario actual (stock de cada producto en cada lote)
# --------------------------------------------------------------------------- #
@router.post("/inventario", status_code=status.HTTP_201_CREATED)
def crear_inventario(
    data: InventarioActualCreate,
    use_case: StockUseCases = Depends(get_stock_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Registra stock inicial de un producto propio en un lote propio."""
    return use_case.crear_inventario_actual(
        producto_id=data.producto_id,
        lote_id=data.lote_id,
        cantidad_actual=data.cantidad_actual,
        umbral_minimo=data.umbral_minimo,
        usuario_id=usuario_id,
    )


@router.get("/inventario/{lote_id}", status_code=status.HTTP_200_OK)
def obtener_inventario_por_lote(
    lote_id: int,
    use_case: StockUseCases = Depends(get_stock_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Inventario actual de un lote del usuario."""
    return use_case.obtener_inventario(lote_id, usuario_id)


@router.put("/inventario/{inventario_id}", status_code=status.HTTP_200_OK)
def actualizar_inventario(
    inventario_id: int,
    data: InventarioActualUpdate,
    use_case: StockUseCases = Depends(get_stock_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Actualiza la cantidad y el umbral mínimo de un registro propio."""
    return use_case.actualizar_inventario_actual(
        inventario_id=inventario_id,
        cantidad_actual=data.cantidad_actual,
        umbral_minimo=data.umbral_minimo,
        usuario_id=usuario_id,
    )


@router.delete("/inventario/{inventario_id}", status_code=status.HTTP_200_OK)
def eliminar_inventario(
    inventario_id: int,
    use_case: StockUseCases = Depends(get_stock_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Elimina un registro de inventario propio."""
    return use_case.eliminar_inventario_actual(inventario_id, usuario_id)


# --------------------------------------------------------------------------- #
# Análisis de imágenes (actualiza el inventario del lote)
# --------------------------------------------------------------------------- #
def _procesar_con(vision_adapter, repo, file: UploadFile, lote_id: int, usuario_id: str):
    use_case = construir_caso_imagen(repo, vision_adapter)
    return use_case.procesar_imagen(
        file_obj=file.file,
        filename=file.filename,
        lote_id=lote_id,
        usuario_id=usuario_id,
    )


class CorreccionDeteccion(BaseModel):
    indice: int = Field(..., ge=0, description="Posición de la detección en detalle_detecciones (empieza en 0)")
    producto: Optional[str] = Field(None, max_length=100, description="Producto correcto; vacío = no era un producto")


class CorreccionesRequest(BaseModel):
    correcciones: List[CorreccionDeteccion] = Field(..., min_length=1, max_length=100)


@router.post("/procesar-imagen/{historial_id}/correcciones", status_code=status.HTTP_200_OK)
def corregir_detecciones(
    historial_id: int,
    datos: CorreccionesRequest,
    repo: PostgresInventoryRepository = Depends(get_repository),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """
    Corrige lo que detectó la IA en un análisis: cambia el producto de un grupo o lo marca como
    "no es un producto". Ajusta el stock solo en la diferencia y guarda la corrección en el historial.
    """
    use_case = construir_caso_imagen(repo, modelo_vision=None)   # no se llama al modelo
    return use_case.corregir_detecciones(
        historial_id, usuario_id, [c.model_dump() for c in datos.correcciones]
    )


@router.post("/procesar-imagen", status_code=status.HTTP_200_OK)
def procesar_imagen_inventario(
    lote_id: int = Form(...),
    file: UploadFile = File(...),
    repo: PostgresInventoryRepository = Depends(get_repository),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Analiza la foto con Gemini y actualiza el inventario del lote."""
    return _procesar_con(GeminiVisionAdapter(db_engine=repo.engine), repo, file, lote_id, usuario_id)


@router.post("/procesar-imagen-yolo", status_code=status.HTTP_200_OK)
def procesar_imagen_inventario_yolo(
    lote_id: int = Form(...),
    file: UploadFile = File(...),
    repo: PostgresInventoryRepository = Depends(get_repository),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Analiza la foto localmente con YOLO y actualiza el inventario del lote."""
    from src.adapters.outbound.ai.yolo_vision_adapter import YoloVisionAdapter   # carga PyTorch: solo aquí
    return _procesar_con(YoloVisionAdapter(db_engine=repo.engine, usuario_id=usuario_id), repo, file, lote_id, usuario_id)


@router.post("/procesar-imagen-roboflow", status_code=status.HTTP_200_OK)
def procesar_imagen_inventario_roboflow(
    lote_id: int = Form(...),
    file: UploadFile = File(...),
    repo: PostgresInventoryRepository = Depends(get_repository),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Analiza la foto con el modelo entrenado en Roboflow y actualiza el inventario."""
    from src.adapters.outbound.ai.roboflow_vision_adapter import RoboflowVisionAdapter
    return _procesar_con(RoboflowVisionAdapter(db_engine=repo.engine, usuario_id=usuario_id), repo, file, lote_id, usuario_id)
