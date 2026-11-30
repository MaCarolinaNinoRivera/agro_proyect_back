import time
from typing import List

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from src.adapters.inbound.http.dependencies import (
    obtener_usuario_id_actual,
    verificar_token_activo as get_current_user,
)
from src.adapters.inbound.http.dtos.inventory_dto import ProductoCreate
from src.adapters.inbound.http.inventory_deps import get_product_use_cases
from src.application.product_use_cases import ProductUseCases
from src.application.reconocer_producto import ReconocedorProductos

router = APIRouter(prefix="/api/v1/productos", tags=["Productos"])

@router.post("", status_code=status.HTTP_201_CREATED)
def crear_producto(
    producto_data: ProductoCreate,
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Registra un producto en el catálogo del usuario."""
    return use_case.crear_producto(
        nombre=producto_data.nombre,
        categoria=producto_data.categoria,
        unidad_medida=producto_data.unidad_medida,
        descripcion=producto_data.descripcion,
        usuario_id=usuario_id,
        peso_promedio_kg=producto_data.peso_promedio_kg,
    )

@router.get("", status_code=status.HTTP_200_OK)
def listar_productos(
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """Productos del usuario."""
    return use_case.obtener_productos(usuario_id)

_CATALOGO = {"nombres": [], "cargado": 0.0}
_CATALOGO_SEGUNDOS = 3600
_reconocedor = None
_POR_CIUDAD: dict = {}

def _catalogo_ciudad(ciudad: str) -> List[str]:
    """Productos reportados en la ciudad en el último medio año (una hora en memoria por ciudad)."""
    from src.adapters.outbound.database.visual_repository import VisualRepository

    cargado, nombres = _POR_CIUDAD.get(ciudad, (0.0, []))
    if time.time() - cargado > _CATALOGO_SEGUNDOS:
        nombres = VisualRepository().nombres_productos(ciudad=ciudad, semanas=26)
        _POR_CIUDAD[ciudad] = (time.time(), nombres)
    return nombres

def _catalogo_sipsa() -> List[str]:
    """Nombres del DANE con precio en el último año (en memoria por una hora)."""
    if not _CATALOGO["nombres"] or time.time() - _CATALOGO["cargado"] > _CATALOGO_SEGUNDOS:
        from src.adapters.outbound.database.visual_repository import VisualRepository
        _CATALOGO["nombres"] = VisualRepository().nombres_productos(semanas=52)
        _CATALOGO["cargado"] = time.time()
    return _CATALOGO["nombres"]

def get_reconocedor() -> ReconocedorProductos:
    global _reconocedor
    if _reconocedor is None:
        from src.adapters.outbound.market.sipsa_semanal_central_adapter import SipsaSemanalCentralAdapter
        from src.adapters.outbound.ai.vision_fichas import FICHAS

        adaptador = SipsaSemanalCentralAdapter()
        _reconocedor = ReconocedorProductos(adaptador._buscar, _catalogo_sipsa, adaptador.sinonimos,
                                            conocidos=[f.nombre for f in FICHAS])
    return _reconocedor

@router.get("/reconocer", status_code=status.HTTP_200_OK)
def reconocer_producto(
    nombre: str = Query(..., min_length=1, max_length=100, description="Lo que el usuario escribió, ej. 'sanahoria'"),
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    """
    Dice si el nombre se reconoce en los precios del DANE: 'reconocido', 'parecido' (con sugerencias),
    'no_reconocido' o 'incompleto'. También avisa si el usuario ya tiene un producto con ese nombre.
    """
    from src.adapters.outbound.database.pronosticos_repository import PronosticosRepository

    existentes = [getattr(p, "nombre", None) or (p.get("nombre") if isinstance(p, dict) else "") for p in use_case.obtener_productos(usuario_id)]
    ciudad = PronosticosRepository().ciudad_de_usuario(usuario_id)
    locales = _catalogo_ciudad(ciudad) if ciudad else None
    return get_reconocedor().reconocer(nombre, existentes, ciudad=ciudad, locales=locales)

@router.get("/{producto_id}", status_code=status.HTTP_200_OK)
def obtener_producto(
    producto_id: int,
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.obtener_producto_por_id(producto_id, usuario_id)

@router.put("/{producto_id}", status_code=status.HTTP_200_OK)
def actualizar_producto(
    producto_id: int,
    producto_data: ProductoCreate,
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.actualizar_producto(
        producto_id=producto_id,
        nombre=producto_data.nombre,
        categoria=producto_data.categoria,
        unidad_medida=producto_data.unidad_medida,
        descripcion=producto_data.descripcion,
        usuario_id=usuario_id,
        peso_promedio_kg=producto_data.peso_promedio_kg,
    )

@router.delete("/{producto_id}", status_code=status.HTTP_200_OK)
def eliminar_producto(
    producto_id: int,
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    current_user: dict = Depends(get_current_user),
):
    return use_case.eliminar_producto(producto_id, usuario_id)

class FusionarProductoIn(BaseModel):
    producto_destino_id: int = Field(..., gt=0, description="El producto correcto")

@router.post("/{producto_id}/fusionar", status_code=status.HTTP_200_OK)
def fusionar_producto(
    producto_id: int,
    datos: FusionarProductoIn,
    use_case: ProductUseCases = Depends(get_product_use_cases),
    usuario_id: str = Depends(obtener_usuario_id_actual),
):
    """
    Corrige un producto mal identificado: su stock, movimientos, gastos y receta
    pasan al producto correcto, y el producto equivocado se elimina.
    """
    return use_case.fusionar_productos(producto_id, datos.producto_destino_id, usuario_id)
