from typing import Optional

from fastapi import APIRouter, Depends, Query, status

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.inbound.http.dtos.cuentas_dto import AbonoAnular, AbonoIn
from src.adapters.inbound.http.inventory_deps import get_cuentas_use_cases
from src.application.cuentas_use_cases import CuentasUseCases

router = APIRouter(prefix="/api/v1/cuentas", tags=["Mis cuentas"])

@router.get("/resumen", status_code=status.HTTP_200_OK)
def resumen_cuentas(
    mes: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$", description="AAAA-MM; por defecto, este mes"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    """Me deben, debo (por persona) y lo que entró y salió en el mes."""
    return casos.resumen(usuario_id, mes)

@router.get("/fiados", status_code=status.HTTP_200_OK)
def listar_fiados(
    sentido: Optional[str] = Query(None, pattern="^(ME_DEBEN|DEBO)$"),
    pendientes: bool = Query(True, description="Solo los que todavía tienen saldo"),
    persona_id: Optional[int] = Query(None, gt=0),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    return casos.fiados(usuario_id, sentido, pendientes, persona_id)

@router.get("/fiados/{fiado_id}", status_code=status.HTTP_200_OK)
def detalle_fiado(
    fiado_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    """El fiado con su saldo, la venta (o los gastos) que lo forman y sus abonos."""
    return casos.detalle(fiado_id, usuario_id)

@router.post("/fiados/{fiado_id}/abonos", status_code=status.HTTP_201_CREATED)
def registrar_abono(
    fiado_id: int,
    datos: AbonoIn,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    """'Juan me abonó $50.000'. No puede pasar de lo que falta."""
    return casos.abonar(usuario_id, fiado_id, datos.valor, datos.fecha, datos.nota)

@router.post("/abonos/{abono_id}/anular", status_code=status.HTTP_200_OK)
def anular_abono(
    abono_id: int,
    datos: AbonoAnular,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    return casos.anular_abono(usuario_id, abono_id, datos.motivo)

@router.get("/personas", status_code=status.HTTP_200_OK)
def listar_personas(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: CuentasUseCases = Depends(get_cuentas_use_cases),
):
    """Para sugerir el nombre al fiar: las personas con deudas recientes primero."""
    return casos.personas(usuario_id)
