import logging
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Path, Query, UploadFile, status
from pydantic import BaseModel, Field

from src.adapters.inbound.http.dependencies import requerir_roles
from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.geo_admin_repository import GeoAdminRepository
from src.adapters.outbound.database.geo_repository import GeoRepository
from src.adapters.outbound.geo.copernicus_dem_adapter import CopernicusDemAdapter
from src.application.errors import Conflicto, RecursoNoEncontrado
from src.application.municipios_use_cases import (
    TAMANO_MAXIMO_CSV,
    CargaMunicipiosUseCase,
    leer_csv_divipola,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/geo", tags=["Administración · Ubicación"])

ROL_ADMIN = "ADMIN"
NOMBRE_CANDADO = "carga_municipios"

class EquivalenciaRequest(BaseModel):
    codigo_divipola: str = Field(..., pattern=r"^\d{5}$")
    nota: Optional[str] = Field(None, max_length=500)

def _caso_de_uso() -> CargaMunicipiosUseCase:
    return CargaMunicipiosUseCase(GeoAdminRepository(), CopernicusDemAdapter())

def _ejecutar_en_segundo_plano(carga_id: int, filas=None, advertencias=None, recalcular_altitud=False) -> None:
    """
    Corre la carga después de responder. El candado evita que dos cargas se pisen,
    aunque las pidan dos administradores a la vez o la API tenga varios workers.
    """
    repo = GeoAdminRepository()
    candado = CandadoProceso(NOMBRE_CANDADO)
    try:
        if not candado.adquirir():
            repo.actualizar_carga(carga_id, {}, estado="error", error="Ya había otra carga en curso.")
            return
        CargaMunicipiosUseCase(repo, CopernicusDemAdapter()).ejecutar(
            carga_id=carga_id, filas=filas, advertencias=advertencias, recalcular_altitud=recalcular_altitud,
        )
        logger.info("Carga de municipios #%s terminada.", carga_id)
    except Exception:
        logger.exception("Carga de municipios #%s falló.", carga_id)  # el error ya quedó en geo.cargas
    finally:
        candado.liberar()
        GeoRepository.vaciar_cache()

def _iniciar(tipo: str, usuario_id: Optional[str], archivo: Optional[str], filas: Optional[int]) -> int:
    repo = GeoAdminRepository()
    if repo.hay_carga_en_curso():
        raise Conflicto("Ya hay una carga de municipios en curso. Espera a que termine.")
    return repo.crear_carga(tipo, usuario_id, archivo, filas)

@router.post("/municipios/cargar", status_code=status.HTTP_202_ACCEPTED)
def cargar_divipola(
    background_tasks: BackgroundTasks,
    archivo: UploadFile = File(..., description="CSV del DIVIPOLA descargado de datos.gov.co"),
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """
    Recibe el CSV del DIVIPOLA. Lo valida de inmediato (si tiene errores, responde 400 y no
    toca la base) y luego, en segundo plano: guarda los municipios, calcula la altitud, enlaza
    las ciudades SIPSA, calcula la ciudad más cercana y asigna municipio a los usuarios.
    """
    contenido = archivo.file.read(TAMANO_MAXIMO_CSV + 1)
    lectura = leer_csv_divipola(contenido)

    carga_id = _iniciar("csv_divipola", token_info.get("sub"), archivo.filename, len(lectura.filas))
    background_tasks.add_task(_ejecutar_en_segundo_plano, carga_id, lectura.filas, lectura.advertencias)
    return {
        "carga_id": carga_id,
        "filas": len(lectura.filas),
        "advertencias": lectura.advertencias,
        "mensaje": f"Archivo válido con {len(lectura.filas)} municipios. La carga sigue en segundo plano.",
    }

@router.post("/municipios/recalcular", status_code=status.HTTP_202_ACCEPTED)
def recalcular(
    background_tasks: BackgroundTasks,
    altitud: str = Query("faltantes", pattern="^(faltantes|todas)$",
                         description="'faltantes' solo consulta los municipios sin altitud"),
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Sin subir archivo: completa altitudes, vuelve a cruzar SIPSA y recalcula cercanas y usuarios."""
    carga_id = _iniciar("recalculo", token_info.get("sub"), None, None)
    background_tasks.add_task(_ejecutar_en_segundo_plano, carga_id, None, None, altitud == "todas")
    return {"carga_id": carga_id, "mensaje": "Recálculo iniciado."}

@router.get("/resumen")
def resumen(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """
    Estado de la ubicación para el panel: municipios cargados y con altitud, ciudades SIPSA
    enlazadas y por revisar, campesinos sin municipio o sin confirmar, y la última carga.
    """
    repo = GeoAdminRepository()
    datos = repo.resumen()
    pendientes = []
    if datos["municipios"]["total"]:
        pendientes = [c for c in CargaMunicipiosUseCase(repo).estado_cruce()
                      if c["activo"] and c["metodo"] in ("solo_nombre_sugerido", "sin_cruce")]
    datos["ciudades_sipsa"]["por_revisar"] = len(pendientes)
    return datos

@router.get("/cargas")
def listar_cargas(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Últimas 20 cargas, la más reciente primero."""
    return GeoAdminRepository().listar_cargas()

@router.get("/cargas/{carga_id}")
def obtener_carga(carga_id: int = Path(..., gt=0), _admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Estado y resumen de una carga. La app lo consulta cada pocos segundos mientras está en curso."""
    carga = GeoAdminRepository().obtener_carga(carga_id)
    if not carga:
        raise RecursoNoEncontrado("La carga no existe.")
    return carga

@router.get("/ciudades-sipsa")
def estado_ciudades_sipsa(
    solo_pendientes: bool = Query(False),
    _admin: dict = Depends(requerir_roles([ROL_ADMIN])),
) -> List[dict]:
    """
    Cada ciudad SIPSA con el municipio que le corresponde y cómo se decidió:
    equivalencia_manual, alias, departamento_y_nombre, solo_nombre_sugerido (confirmar) o sin_cruce (corregir).
    """
    detalle = _caso_de_uso().estado_cruce()
    if solo_pendientes:
        detalle = [c for c in detalle if c["metodo"] in ("solo_nombre_sugerido", "sin_cruce")]
    return detalle

@router.put("/ciudades-sipsa/{ciudad_id}/municipio")
def asignar_municipio_a_ciudad(
    body: EquivalenciaRequest,
    ciudad_id: int = Path(..., gt=0),
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """
    Corrige a mano a qué municipio corresponde una ciudad SIPSA. Queda guardado para las próximas
    cargas, y se recalculan de inmediato las ciudades cercanas y los usuarios.
    """
    if GeoAdminRepository().hay_carga_en_curso():
        raise Conflicto("Hay una carga de municipios en curso. Espera a que termine.")
    resultado = _caso_de_uso().asignar_municipio_a_ciudad(
        ciudad_id, body.codigo_divipola, token_info.get("sub"), body.nota,
    )
    GeoRepository.vaciar_cache()
    return {"mensaje": "Ciudad SIPSA enlazada.", **resultado}
