from fastapi import APIRouter, Depends, status

from src.adapters.inbound.http.dependencies import (
    obtener_usuario_id_actual,
    verificar_token_activo as get_current_user,
)
from src.adapters.inbound.http.dtos.inventory_dto import LoteFincaCreate
from src.adapters.inbound.http.inventory_deps import get_batch_use_cases
from src.application.batch_use_cases import BatchUseCases

router = APIRouter(prefix="/api/v1/lotes", tags=["Lotes"])

@router.post("", status_code=status.HTTP_201_CREATED)
def crear_lote(
    lote_data: LoteFincaCreate,
    use_case: BatchUseCases = Depends(get_batch_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.crear_lote_finca(
        nombre=lote_data.nombre,
        ubicacion_descripcion=lote_data.ubicacion_descripcion,
        usuario_id=usuario_id,
    )

@router.get("", status_code=status.HTTP_200_OK)
def listar_lotes(
    use_case: BatchUseCases = Depends(get_batch_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_lotes_finca(usuario_id)

@router.get("/{lote_id}", status_code=status.HTTP_200_OK)
def obtener_lote(
    lote_id: int,
    use_case: BatchUseCases = Depends(get_batch_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_lote_finca_por_id(lote_id, usuario_id)

@router.put("/{lote_id}", status_code=status.HTTP_200_OK)
def actualizar_lote(
    lote_id: int,
    lote_data: LoteFincaCreate,
    use_case: BatchUseCases = Depends(get_batch_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.actualizar_lote_finca(
        lote_id=lote_id,
        nombre=lote_data.nombre,
        ubicacion_descripcion=lote_data.ubicacion_descripcion,
        usuario_id=usuario_id,
    )

@router.delete("/{lote_id}", status_code=status.HTTP_200_OK)
def eliminar_lote(
    lote_id: int,
    use_case: BatchUseCases = Depends(get_batch_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.eliminar_lote_finca(lote_id, usuario_id)
