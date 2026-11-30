from functools import lru_cache
from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.inbound.http.pronosticos_routes import get_pronosticos_use_cases
from src.adapters.outbound.database.visual_repository import VisualRepository
from src.adapters.outbound.market.sipsa_semanal_central_adapter import SipsaSemanalCentralAdapter
from src.application.donde_vender import DondeVenderUseCases
from src.application.visual_use_cases import VisualUseCases

router = APIRouter(prefix="/api/v1/visual", tags=["Visualizaciones"])

@lru_cache
def get_visual_use_cases() -> VisualUseCases:
    return VisualUseCases(VisualRepository(), get_pronosticos_use_cases(), SipsaSemanalCentralAdapter()._buscar)

@lru_cache
def get_donde_vender_use_cases() -> DondeVenderUseCases:
    return DondeVenderUseCases(get_visual_use_cases())

@router.get("/productos")
def productos(texto: Optional[str] = Query(None, description="Filtrar por nombre (ej. 'papa')"),
              _usuario: str = Depends(obtener_usuario_id_actual),
              uc: VisualUseCases = Depends(get_visual_use_cases)):
    """Productos con precios recientes, con su grupo y en cuántas centrales se reportan. Para el buscador del mapa."""
    return uc.productos(texto)

@router.get("/destacados")
def destacados(alcance: str = Query("pais", description="pais · ciudad (la del usuario) · central"),
               mercado: Optional[str] = Query(None, description="La central, si alcance=central"),
               usuario_id: str = Depends(obtener_usuario_id_actual),
               uc: VisualUseCases = Depends(get_visual_use_cases)):
    """
    Lo más destacado de la última semana en los precios mayoristas de verduras, frutas, tubérculos y granos:
    lo que más subió y bajó frente a la semana anterior, y lo más caro o barato frente a sus 26 semanas
    anteriores. Cada valor es la mediana entre las centrales del alcance.
    """
    return uc.destacados(str(usuario_id), alcance, mercado)

@router.get("/donde-vender")
def donde_vender(radio_km: int = Query(300, description="Hasta qué distancia buscar centrales: 100, 200, 300 o 500 km"),
                 ciudad: Optional[str] = Query(None), mercado: Optional[str] = Query(None),
                 usuario_id: str = Depends(obtener_usuario_id_actual),
                 uc: DondeVenderUseCases = Depends(get_donde_vender_use_cases)):
    """
    Para cada producto del usuario: las centrales cercanas que lo compran, ordenadas por precio de la
    última semana, y cuánto más o menos pagan que la suya. Primero los que tienen dónde venderse mejor.
    """
    return uc.calcular(str(usuario_id), radio_km, ciudad, mercado)

@router.get("/mis-productos")
def mis_productos(semanas: int = Query(12, ge=4, le=104, description="Semanas de historia"),
                  ciudad: Optional[str] = Query(None), mercado: Optional[str] = Query(None),
                  usuario_id: str = Depends(obtener_usuario_id_actual),
                  uc: VisualUseCases = Depends(get_visual_use_cases)):
    """
    Una tarjeta por producto del usuario: historia semanal (precio, mínimo y máximo) y el pronóstico a 1, 2 y 4
    semanas con su rango, listos para una gráfica de "abanico". Primero los productos con alerta.
    """
    return uc.mis_productos(str(usuario_id), semanas, ciudad, mercado)

@router.get("/mapa")
def mapa(producto: str = Query(..., description="Nombre del producto (ej. 'tomate chonto', 'cebolla larga')"),
         _usuario: str = Depends(obtener_usuario_id_actual),
         uc: VisualUseCases = Depends(get_visual_use_cases)):
    """
    Un producto en todas las centrales del país, la última semana: precio, comparación con la mediana nacional,
    cambio de la semana, qué tan INUSUAL es ese cambio para esa central, y volatilidad. Con coordenadas
    para los puntos del mapa y un resumen por departamento (código DANE) para colorear el mapa.
    """
    return uc.mapa(producto)

@router.get("/calendario")
def calendario(productos: Optional[List[str]] = Query(None, description="Productos (por defecto, los del usuario)"),
               ciudad: Optional[str] = Query(None), mercado: Optional[str] = Query(None),
               usuario_id: str = Depends(obtener_usuario_id_actual),
               uc: VisualUseCases = Depends(get_visual_use_cases)):
    """
    Patrón de precios mes a mes (historia desde 2016): cuánto más caro o barato suele estar cada producto
    cada mes, qué tan repetible es, y sus meses más caro y más barato. Para decidir qué sembrar y cuándo vender.
    """
    return uc.calendario(str(usuario_id), productos, ciudad, mercado)

@lru_cache
def get_region_use_cases():
    from src.adapters.outbound.database.visual_repository import VisualRepository
    from src.application.region_use_cases import RegionUseCases
    return RegionUseCases(VisualRepository())

@router.get("/regiones")
def regiones(_usuario: str = Depends(obtener_usuario_id_actual)):
    """Los departamentos con centrales que reportaron precios en las últimas semanas (para colorear el mapa)."""
    return get_region_use_cases().regiones()

@router.get("/region/{codigo}")
def region(codigo: str, central: Optional[str] = Query(None, description="Central a mostrar (por defecto, la de más productos o la más cercana)"),
           _usuario: str = Depends(obtener_usuario_id_actual)):
    """
    Los productos que se venden en las centrales de un departamento, con su precio y su cambio
    frente a la semana anterior. Si el departamento no tiene centrales, las más cercanas.
    """
    from fastapi import HTTPException
    from src.application.region_use_cases import RegionNoEncontrada
    try:
        return get_region_use_cases().region(codigo, central)
    except RegionNoEncontrada:
        raise HTTPException(status_code=404, detail=f"No existe el departamento con código '{codigo}'.")
