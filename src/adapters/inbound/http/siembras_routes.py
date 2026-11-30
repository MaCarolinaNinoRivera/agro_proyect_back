from dataclasses import asdict
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.inbound.http.dtos.siembras_dto import SiembraActualizar, SiembraCerrar, SiembraCrear
from src.adapters.inbound.http.inventory_deps import get_siembra_use_cases
from src.application.siembra_use_cases import SiembraUseCases
from src.domain.siembras_entities import Siembra

router = APIRouter(prefix="/api/v1/siembras", tags=["Siembras"])

def _a_respuesta(siembra: Siembra) -> dict:
    return {**asdict(siembra), "nombre": siembra.nombre, "activa": siembra.activa}

@router.get("")
def listar_siembras(
    estado: Optional[str] = Query(None, description="ACTIVA o CERRADA"),
    producto_id: Optional[int] = None,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> List[dict]:
    """Con producto_id, el front sabe qué siembras ofrecer al registrar una cosecha o venta."""
    return [_a_respuesta(s) for s in casos.listar(usuario_id, estado, producto_id)]

@router.post("", status_code=status.HTTP_201_CREATED)
def crear_siembra(
    datos: SiembraCrear,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> dict:
    return _a_respuesta(
        casos.crear(usuario_id, datos.producto_id, datos.fecha_siembra, datos.terreno, datos.notas)
    )

@router.get("/{siembra_id}")
def detalle_siembra(
    siembra_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> dict:
    """La siembra con sus gastos, cosechas, ventas y totales."""
    detalle = casos.detalle(siembra_id, usuario_id)
    return {**detalle, "siembra": _a_respuesta(detalle["siembra"])}

@router.patch("/{siembra_id}")
def actualizar_siembra(
    siembra_id: int,
    datos: SiembraActualizar,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> dict:
    return _a_respuesta(
        casos.actualizar(siembra_id, usuario_id, datos.fecha_siembra, datos.notas, datos.terreno)
    )

@router.post("/{siembra_id}/cerrar")
def cerrar_siembra(
    siembra_id: int,
    datos: SiembraCerrar,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> dict:
    return _a_respuesta(casos.cerrar(siembra_id, usuario_id, datos.fecha_cierre))

@router.post("/{siembra_id}/reabrir")
def reabrir_siembra(
    siembra_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> dict:
    return _a_respuesta(casos.reabrir(siembra_id, usuario_id))

@router.delete("/{siembra_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_siembra(
    siembra_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: SiembraUseCases = Depends(get_siembra_use_cases),
) -> None:
    """Solo si está vacía; con registros responde 400 y pide cerrarla."""
    casos.eliminar(siembra_id, usuario_id)
