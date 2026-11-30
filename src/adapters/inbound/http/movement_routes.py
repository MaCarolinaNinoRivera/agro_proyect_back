from typing import Optional

from fastapi import APIRouter, Depends, Query, status

from src.adapters.inbound.http.dependencies import (
    obtener_usuario_id_actual,
    verificar_token_activo as get_current_user,
)
from src.adapters.inbound.http.dtos.inventory_dto import (
    MovimientoAnular,
    MovimientoCreate,
    MovimientoSiembra,
    MovimientoUpdate,
)
from src.adapters.inbound.http.inventory_deps import get_movement_use_cases
from src.application.movement_use_cases import INFERIR, MovementUseCases

router = APIRouter(prefix="/api/v1/movimientos", tags=["Movimientos"])

@router.post("", status_code=status.HTTP_201_CREATED)
def registrar_movimiento(
    mov_data: MovimientoCreate,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """
    Registra el movimiento y actualiza el inventario. Una cosecha o una venta se anota
    a su siembra: la que se envíe, o la que la app encuentre si no se envía siembra_id.
    """
    siembra = mov_data.siembra_id if "siembra_id" in mov_data.model_fields_set else INFERIR
    return use_case.registrar_movimiento(
        producto_id=mov_data.producto_id,
        lote_id=mov_data.lote_id,
        usuario_id=usuario_id,
        tipo_movimiento=mov_data.tipo_movimiento,
        motivo_movimiento=mov_data.motivo_movimiento,
        cantidad=mov_data.cantidad,
        detalles=mov_data.detalles,
        precio_unitario=mov_data.precio_unitario,
        siembra_id=siembra,
        fiado=mov_data.fiado.model_dump() if mov_data.fiado else None,
    )

@router.get("", status_code=status.HTTP_200_OK)
def listar_movimientos(
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_movimientos(usuario_id)

@router.get("/buscar", status_code=status.HTTP_200_OK)
def buscar_movimientos(
    lote_id: Optional[int] = Query(None, gt=0),
    tipo: Optional[str] = Query(None, pattern="^(ENTRADA|SALIDA)$"),
    por_clasificar: bool = Query(False),
    limite: int = Query(50, ge=1, le=200),
    cursor: Optional[str] = Query(None, max_length=200),
    siembra_id: Optional[int] = Query(None, gt=0),
    incluir_anulados: bool = Query(False, description="Mostrar también los movimientos anulados"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: MovementUseCases = Depends(get_movement_use_cases),
):
    """
    Movimientos paginados, los más recientes primero.
    Para la siguiente página, envía el 'siguiente_cursor' de la respuesta anterior.
    Va ANTES de /{movimiento_id}: si no, "buscar" se tomaría como un id.
    """
    return use_case.buscar_movimientos(
        usuario_id, lote_id, tipo, por_clasificar, limite, cursor,
        siembra_id=siembra_id, incluir_anulados=incluir_anulados,
    )

@router.get("/lote/{lote_id}", status_code=status.HTTP_200_OK)
def listar_movimientos_por_lote(
    lote_id: int,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_movimientos_por_lote(lote_id, usuario_id)

@router.get("/{movimiento_id}", status_code=status.HTTP_200_OK)
def obtener_movimiento(
    movimiento_id: int,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_movimiento_por_id(movimiento_id, usuario_id)

@router.patch("/{movimiento_id}", status_code=status.HTTP_200_OK)
def actualizar_motivo_movimiento(
    movimiento_id: int,
    mov_data: MovimientoUpdate,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Corrige el motivo de un movimiento (no cambia el stock). La siembra sigue al motivo."""
    return use_case.actualizar_motivo_movimiento(
        movimiento_id=movimiento_id,
        motivo_movimiento=mov_data.motivo_movimiento,
        detalles=mov_data.detalles,
        usuario_id=usuario_id,
        precio_unitario=mov_data.precio_unitario,
    )

@router.put("/{movimiento_id}/siembra", status_code=status.HTTP_200_OK)
def cambiar_siembra_movimiento(
    movimiento_id: int,
    datos: MovimientoSiembra,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
):
    """Cambia la siembra de una cosecha o una venta (null = sin siembra). No toca el inventario."""
    return use_case.cambiar_siembra(movimiento_id, usuario_id, datos.siembra_id)

@router.post("/{movimiento_id}/anular", status_code=status.HTTP_200_OK)
def anular_movimiento(
    movimiento_id: int,
    datos: MovimientoAnular,
    use_case: MovementUseCases = Depends(get_movement_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
):
    """
    Anula el movimiento (no lo borra) y devuelve el inventario a como estaba, en una sola
    operación. Deja de contar en la siembra, en las cuentas y en las tendencias.
    """
    return use_case.anular_movimiento(movimiento_id, usuario_id, datos.motivo)
