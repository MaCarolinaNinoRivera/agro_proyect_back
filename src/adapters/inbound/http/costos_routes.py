from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, status

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.inbound.http.dtos.costos_dto import (
    GastoAnular,
    GastoCreate,
    GastosASiembra,
    InsumoCreate,
    InsumoUpdate,
    RecetaIn,
)
from src.adapters.inbound.http.inventory_deps import (
    get_gasto_use_cases,
    get_insumo_use_cases,
    get_receta_use_cases,
)
from src.application.costos_use_cases import GastoUseCases, InsumoUseCases, RecetaUseCases


insumos_router = APIRouter(prefix="/api/v1/insumos", tags=["Insumos"])

@insumos_router.get("", status_code=status.HTTP_200_OK)
def listar_insumos(
    incluir_inactivos: bool = Query(False, description="Incluir los insumos desactivados"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: InsumoUseCases = Depends(get_insumo_use_cases),
):
    """Catálogo de insumos del usuario (abono, semilla, empaque...)."""
    return use_case.listar(usuario_id, incluir_inactivos)

@insumos_router.post("", status_code=status.HTTP_201_CREATED)
def crear_insumo(
    datos: InsumoCreate,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: InsumoUseCases = Depends(get_insumo_use_cases),
):
    return use_case.crear(usuario_id, **datos.model_dump())

@insumos_router.get("/{insumo_id}", status_code=status.HTTP_200_OK)
def obtener_insumo(
    insumo_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: InsumoUseCases = Depends(get_insumo_use_cases),
):
    return use_case.obtener(insumo_id, usuario_id)

@insumos_router.put("/{insumo_id}", status_code=status.HTTP_200_OK)
def actualizar_insumo(
    insumo_id: int,
    datos: InsumoUpdate,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: InsumoUseCases = Depends(get_insumo_use_cases),
):
    cambios = datos.model_dump()
    if cambios.get("activo") is None:
        cambios.pop("activo")
    return use_case.actualizar(insumo_id, usuario_id, **cambios)

@insumos_router.delete("/{insumo_id}", status_code=status.HTTP_200_OK)
def desactivar_insumo(
    insumo_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: InsumoUseCases = Depends(get_insumo_use_cases),
):
    """Desactiva el insumo (no lo borra): sus gastos y recetas se conservan."""
    return use_case.desactivar(insumo_id, usuario_id)

gastos_router = APIRouter(prefix="/api/v1/gastos", tags=["Gastos"])

@gastos_router.get("", status_code=status.HTTP_200_OK)
def listar_gastos(
    lote_id: Optional[int] = Query(None),
    producto_id: Optional[int] = Query(None),
    siembra_id: Optional[int] = Query(None),
    desde: Optional[date] = Query(None, description="AAAA-MM-DD"),
    hasta: Optional[date] = Query(None, description="AAAA-MM-DD"),
    incluir_anulados: bool = Query(False, description="Mostrar también los gastos anulados"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Gastos del usuario con el nombre de su siembra, con filtros opcionales."""
    return use_case.listar(usuario_id, lote_id, producto_id, desde, hasta, siembra_id, incluir_anulados)

@gastos_router.get("/resumen", status_code=status.HTTP_200_OK)
def resumen_gastos(
    lote_id: Optional[int] = Query(None),
    producto_id: Optional[int] = Query(None),
    siembra_id: Optional[int] = Query(None),
    desde: Optional[date] = Query(None),
    hasta: Optional[date] = Query(None),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Total gastado en la finca por categoría; los gastos de la casa van aparte (gastos_casa)."""
    return use_case.resumen(usuario_id, lote_id, producto_id, desde, hasta, siembra_id)

@gastos_router.get("/sin-siembra", status_code=status.HTTP_200_OK)
def gastos_sin_siembra(
    producto_id: int = Query(..., description="El producto de la siembra"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Gastos de ese producto que no están en ninguna siembra (se anotaron antes de crearla)."""
    return use_case.sin_siembra(usuario_id, producto_id)

@gastos_router.post("/anotar-a-siembra", status_code=status.HTTP_200_OK)
def anotar_gastos_a_siembra(
    datos: GastosASiembra,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Anota a una siembra gastos ya registrados, sin escribirlos de nuevo."""
    return use_case.anotar_a_siembra(usuario_id, datos.siembra_id, datos.gasto_ids)

@gastos_router.post("", status_code=status.HTTP_201_CREATED)
def registrar_gasto(
    datos: GastoCreate,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Registra un gasto. Si es un insumo, actualiza su último precio automáticamente."""
    return use_case.registrar(usuario_id, **datos.model_dump())

@gastos_router.get("/{gasto_id}", status_code=status.HTTP_200_OK)
def obtener_gasto(
    gasto_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    return use_case.obtener(gasto_id, usuario_id)

@gastos_router.put("/{gasto_id}", status_code=status.HTTP_200_OK)
def actualizar_gasto(
    gasto_id: int,
    datos: GastoCreate,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    return use_case.actualizar(gasto_id, usuario_id, **datos.model_dump())

@gastos_router.post("/{gasto_id}/anular", status_code=status.HTTP_200_OK)
def anular_gasto(
    gasto_id: int,
    datos: GastoAnular,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Anula el gasto (no lo borra): deja de contar en todo y queda quién, cuándo y por qué."""
    return use_case.anular(gasto_id, usuario_id, datos.motivo)

@gastos_router.delete("/{gasto_id}", status_code=status.HTTP_200_OK, deprecated=True)
def eliminar_gasto(
    gasto_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: GastoUseCases = Depends(get_gasto_use_cases),
):
    """Obsoleto: ya no borra, anula sin motivo. Usa POST /{gasto_id}/anular."""
    return use_case.eliminar(gasto_id, usuario_id)

recetas_router = APIRouter(prefix="/api/v1/productos/{producto_id}/receta", tags=["Receta del cultivo"])

@recetas_router.get("", status_code=status.HTTP_200_OK)
def obtener_receta(
    producto_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: RecetaUseCases = Depends(get_receta_use_cases),
):
    """Cómo se siembra el producto y qué insumos necesita cada unidad sembrada."""
    return use_case.obtener(producto_id, usuario_id)

@recetas_router.put("", status_code=status.HTTP_200_OK)
def guardar_receta(
    producto_id: int,
    datos: RecetaIn,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: RecetaUseCases = Depends(get_receta_use_cases),
):
    """Crea o reemplaza la receta completa (encabezado e insumos)."""
    cuerpo = datos.model_dump()
    insumos = cuerpo.pop("insumos")
    return use_case.guardar(producto_id, usuario_id, insumos, **cuerpo)

@recetas_router.delete("", status_code=status.HTTP_200_OK)
def eliminar_receta(
    producto_id: int,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: RecetaUseCases = Depends(get_receta_use_cases),
):
    return use_case.eliminar(producto_id, usuario_id)

@recetas_router.get("/plan", status_code=status.HTTP_200_OK)
def plan_de_siembra(
    producto_id: int,
    unidades: float = Query(..., gt=0, description="Cuántas unidades vas a sembrar (ej. 20 plantas)"),
    usuario_id: str = Depends(obtener_usuario_id_actual),
    use_case: RecetaUseCases = Depends(get_receta_use_cases),
):
    """Qué comprar, cuánto cuesta y cuánto vas a cosechar al sembrar N unidades."""
    return use_case.plan_de_siembra(producto_id, usuario_id, unidades)
