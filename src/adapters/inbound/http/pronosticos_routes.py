from functools import lru_cache
from typing import Optional

from fastapi import APIRouter, Depends, Query

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.outbound.database.pronosticos_repository import PronosticosRepository
from src.adapters.outbound.market.sipsa_semanal_central_adapter import SipsaSemanalCentralAdapter
from src.application.pronosticos_use_cases import PronosticosUseCases

router = APIRouter(prefix="/api/v1/pronosticos", tags=["Pronósticos de precios"])

@lru_cache
def get_pronosticos_use_cases() -> PronosticosUseCases:
    return PronosticosUseCases(PronosticosRepository(), SipsaSemanalCentralAdapter()._buscar)

@router.get("")
def mis_pronosticos(
    horizonte: int = Query(2, description="Semanas hacia adelante: 1, 2 o 4"),
    producto: Optional[str] = Query(None, description="Un producto en particular (por nombre)"),
    todos: bool = Query(False, description="Incluir también los demás productos de tu ciudad"),
    ciudad: Optional[str] = Query(None, description="Otra ciudad (por defecto, la de tu perfil)"),
    mercado: Optional[str] = Query(None, description="Central mayorista (por defecto, la principal de la ciudad)"),
    modelo: Optional[str] = Query(None, description="Tipo de modelo (por defecto, el configurado en ML_TIPO_APP)"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: PronosticosUseCases = Depends(get_pronosticos_use_cases),
):
    """
    Pronóstico del precio mayorista de tus productos en la central de tu ciudad.
    Lee lo que calculó la tarea diaria: no ejecuta el modelo. Primero aparecen tus
    productos con alerta, luego los demás tuyos y, si pides 'todos', los del resto de tu ciudad.
    """
    return use_case.pronosticos(str(usuario_id), horizonte, producto, todos, ciudad, mercado, modelo)
