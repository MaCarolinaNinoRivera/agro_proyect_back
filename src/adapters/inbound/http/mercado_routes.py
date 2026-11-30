from functools import lru_cache

from typing import List

from fastapi import APIRouter, Depends, File, Query, UploadFile, status

from src.adapters.inbound.http.dependencies import requerir_roles
from src.adapters.outbound.database.precios_mercado_repository import PreciosMercadoRepository
from src.application.errors import RecursoNoEncontrado, ServicioNoDisponible
from src.application.ingesta_mercado_use_cases import IngestaMercadoUseCases
from datetime import date
from typing import Optional

from src.jobs import cargar_abastecimiento as abastecimiento
from src.jobs.cargar_oni import cargar_oni, consultar_oni
from src.jobs.cargar_sipsa_mensual import cargar_contenido, resumen_por_anio
from src.jobs import boletines_semanales
from src.jobs.ingesta_sipsa import ejecutar_ingesta
from src.jobs.ingesta_sipsa_semanal import ejecutar_ingesta_semanal

router = APIRouter(prefix="/api/v1/mercado", tags=["Mercado (SIPSA)"])
SOLO_ADMIN = Depends(requerir_roles(["ADMIN"]))

@lru_cache
def get_ingesta_mercado_use_cases() -> IngestaMercadoUseCases:
    return IngestaMercadoUseCases(
        PreciosMercadoRepository(),
        ejecutar_ingesta,
        cargar_mensual=cargar_contenido,
        resumen_mensual=resumen_por_anio,
        cargar_abastecimiento=abastecimiento.cargar_contenido,
        resumen_abastecimiento=abastecimiento.resumen_abastecimiento,
        actualizar_boletines=boletines_semanales.actualizar_boletines,
        cargar_boletines=boletines_semanales.cargar_subidos,
        resumen_boletines=boletines_semanales.resumen_boletines,
        ingesta_semanal=ejecutar_ingesta_semanal,
    )

@router.post("/ingestas/sipsa", status_code=status.HTTP_202_ACCEPTED)
def iniciar_ingesta_sipsa(
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """
    Recolecta YA los precios de SIPSA, sin esperar a la tarea de las 5:00 a. m.
    Responde de inmediato (202); el resultado se consulta en GET /ingestas.
    Si ya hay una en curso, responde 409.
    """
    return use_case.iniciar_ingesta_sipsa()

@router.get("/ingestas", status_code=status.HTTP_200_OK)
def listar_ingestas(
    limite: int = Query(20, ge=1, le=100),
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """Últimas recolecciones, la más reciente primero: estado, duración y resultados."""
    return use_case.listar_ingestas(limite)

@router.get("/ingestas/{ingesta_id}", status_code=status.HTTP_200_OK)
def obtener_ingesta(
    ingesta_id: int,
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    ingesta = use_case.obtener_ingesta(ingesta_id)
    if not ingesta:
        raise RecursoNoEncontrado("La ingesta no existe.")
    return ingesta

@router.get("/precios/resumen", status_code=status.HTTP_200_OK)
def resumen_precios(
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """Cuánta historia de precios hay guardada: fechas, registros, productos y ciudades."""
    return use_case.resumen_precios()

@router.post("/precios-mensuales/cargar", status_code=status.HTTP_200_OK)
def cargar_precios_mensuales(
    archivos: List[UploadFile] = File(..., description="Uno o varios CSV mensuales de SIPSA-P (datos.gov.co)"),
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """
    Carga las bases mensuales de SIPSA-P. Responde con el resultado de CADA archivo:
    si uno tiene un formato que no se reconoce, los demás se cargan igual.
    Se puede enviar el mismo archivo otra vez: no duplica.
    """
    leidos = [(a.filename, a.file.read()) for a in archivos]
    return use_case.cargar_precios_mensuales(leidos)

@router.get("/precios-mensuales/resumen", status_code=status.HTTP_200_OK)
def resumen_precios_mensuales(
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """Años cargados: precios, meses, productos y mercados de cada uno."""
    return use_case.resumen_precios_mensuales()

@router.post("/ingestas/oni", status_code=status.HTTP_200_OK)
def actualizar_oni(_admin: dict = SOLO_ADMIN):
    """
    Descarga ya el índice ONI de la NOAA (normalmente se revisa solo una vez por semana).
    Es una descarga pequeña: responde con el resultado.
    """
    resultado = cargar_oni()
    if resultado["estado"] != "OK":
        raise ServicioNoDisponible(f"No se pudo actualizar el ONI: {resultado['error']}")
    return resultado

@router.get("/oni", status_code=status.HTTP_200_OK)
def listar_oni(
    desde: Optional[date] = Query(None, description="AAAA-MM-DD"),
    _admin: dict = SOLO_ADMIN,
):
    """Valor mensual del ONI, con su condición (cálido/frío/neutral) y el episodio oficial."""
    return consultar_oni(desde)

@router.post("/abastecimiento/cargar", status_code=status.HTTP_200_OK)
def cargar_abastecimiento(
    archivo: UploadFile = File(..., description="Series-historicas-abastecimiento-2013-AAAA.xlsx del DANE"),
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """
    Carga las series históricas de abastecimiento: semanal por ciudad y grupo de alimentos,
    y mensual por central. Se puede subir cada vez que el DANE lo actualice: no duplica.
    La respuesta incluye avisos (semanas corregidas o faltantes en el archivo).
    """
    return use_case.cargar_series_abastecimiento(archivo.filename, archivo.file.read())

@router.get("/abastecimiento/resumen", status_code=status.HTTP_200_OK)
def resumen_abastecimiento(
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """Qué periodo cubren las series de abastecimiento cargadas."""
    return use_case.resumen_series_abastecimiento()

@router.post("/ingestas/semanal", status_code=status.HTTP_202_ACCEPTED)
def iniciar_ingesta_semanal(_admin: dict = SOLO_ADMIN,
                            use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases)):
    """
    Recolecta YA la operación semanal del servicio del DANE (~350 productos por central), sin esperar
    al programador. El servicio solo guarda el último año: lo que no se recolecta se pierde.
    """
    return use_case.iniciar_ingesta_semanal()

@router.post("/boletines-semanales/actualizar", status_code=status.HTTP_202_ACCEPTED)
def actualizar_boletines(
    desde: Optional[int] = Query(None, description="Primer año (por defecto, el actual)"),
    hasta: Optional[int] = Query(None, description="Último año (por defecto, el actual)"),
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """
    Descarga y carga los anexos del boletín semanal del DANE de esos años, en segundo plano.
    Salta los que ya están en la base. Para la carga histórica completa: desde=2016.
    """
    return use_case.iniciar_actualizacion_boletines(desde, hasta)

@router.get("/boletines-semanales/estado")
def estado_boletines(_admin: dict = SOLO_ADMIN,
                     use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases)):
    """Estado de la última actualización de boletines: EN_CURSO, OK o ERROR, con su resultado."""
    return use_case.estado_actualizacion_boletines()

@router.post("/boletines-semanales/cargar")
def cargar_boletines(
    archivos: List[UploadFile] = File(..., description="Anexos del boletín semanal (.xls o .xlsx)"),
    _admin: dict = SOLO_ADMIN,
    use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases),
):
    """Carga anexos subidos a mano (por ejemplo, uno que falló). Las fechas salen del título o del nombre."""
    return use_case.cargar_boletines([(a.filename, a.file.read()) for a in archivos])

@router.get("/boletines-semanales/resumen")
def resumen_boletines(_admin: dict = SOLO_ADMIN,
                      use_case: IngestaMercadoUseCases = Depends(get_ingesta_mercado_use_cases)):
    """Por año: semanas, productos, centrales y precios cargados, y los boletines que fallaron."""
    return use_case.resumen_boletines()
