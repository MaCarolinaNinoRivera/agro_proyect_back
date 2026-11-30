from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.inbound.http.inventory_deps import get_alertas_use_cases
from src.application.alertas_use_cases import AlertasUseCases

router = APIRouter(prefix="/api/v1/alertas", tags=["Alertas"])

class AlertasVistas(BaseModel):
    ids: List[int] = Field(..., min_length=1, max_length=200)

class PrecioObjetivoIn(BaseModel):
    precio_kg: float = Field(..., gt=0, examples=[2500])
    producto_id: Optional[int] = Field(None, gt=0)
    producto: Optional[str] = Field(None, max_length=100, description="El nombre, si no se tiene el id")

@router.get("", status_code=status.HTTP_200_OK)
def listar_alertas(
    nuevas: bool = Query(False, description="Solo las que no se han visto"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    return casos.listar(usuario_id, nuevas)

@router.get("/conteo", status_code=status.HTTP_200_OK)
def contar_alertas(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    """Para la campana: cuántas alertas nuevas hay."""
    return casos.conteo(usuario_id)

@router.post("/revisar", status_code=status.HTTP_200_OK)
def revisar_alertas(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    """Revisa las reglas y crea las alertas nuevas (sin repetir). El front lo llama al abrir la app."""
    return casos.revisar(usuario_id)

@router.post("/vistas", status_code=status.HTTP_200_OK)
def marcar_vistas(
    datos: AlertasVistas,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    return casos.marcar_vistas(usuario_id, datos.ids)

@router.post("/{alerta_id}/atendida", status_code=status.HTTP_200_OK)
def atender_alerta(
    alerta_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    return casos.atender(usuario_id, alerta_id)

@router.get("/objetivos", status_code=status.HTTP_200_OK)
def listar_objetivos(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    return casos.objetivos(usuario_id)

@router.post("/objetivos", status_code=status.HTTP_201_CREATED)
def definir_objetivo(
    datos: PrecioObjetivoIn,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    """"Avísame cuando llegue a…". Reemplaza el objetivo anterior del mismo producto."""
    return casos.definir_objetivo(usuario_id, datos.precio_kg, datos.producto_id, datos.producto)

@router.get("/objetivos/sugerencia", status_code=status.HTTP_200_OK)
def sugerir_objetivo(
    producto: str = Query(..., max_length=100),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    """Si la siembra tiene costo por kilo: ese costo + 20 %, para ganar al menos eso."""
    return casos.sugerencia_objetivo(usuario_id, producto)

@router.delete("/objetivos/{objetivo_id}", status_code=status.HTTP_200_OK)
def cancelar_objetivo(
    objetivo_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    casos: AlertasUseCases = Depends(get_alertas_use_cases),
):
    return casos.cancelar_objetivo(usuario_id, objetivo_id)
