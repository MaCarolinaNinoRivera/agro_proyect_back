from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Path, status
from pydantic import BaseModel, Field

from src.adapters.inbound.http.dependencies import requerir_roles
from src.adapters.outbound.clima.gfs_herbie_adapter import GfsHerbieAdapter
from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.clima_repository import ClimaRepository
from src.adapters.outbound.database.tareas_clima_repository import TareasClimaRepository
from src.adapters.outbound.database.validacion_repository import ValidacionRepository
from src.application.tareas_clima import TIPOS, validar as validar_tarea
from src.application.errors import Conflicto, RecursoNoEncontrado
from src.application.validacion_use_case import ValidacionUseCase
from src.application.pronostico_clima_use_case import (
    HORAS_PARA_ALARMA,
    PronosticoClimaUseCase,
    corrida_esperada,
)

router = APIRouter(prefix="/api/v1/admin/clima", tags=["Administración · Clima"])

ROL_ADMIN = "ADMIN"
NOMBRE_CANDADO = "pronostico_gfs"

class AtenderRequest(BaseModel):
    nota: Optional[str] = Field(None, max_length=500)

class TareaRequest(BaseModel):
    tipo: str = Field(..., description="historia_ideam · historia_gfs · recalcular_mi_clima")
    desde: Optional[date] = None
    hasta: Optional[date] = None
    departamentos: Optional[List[str]] = Field(
        None, description="Solo historia_ideam: códigos DIVIPOLA de 2 dígitos (15 Boyacá, 66 Risaralda…). "
                          "Vacío = los departamentos que ya tienen estaciones.")

class EstacionMunicipioRequest(BaseModel):
    """codigo_estacion vacío = el municipio no tiene una estación que lo represente."""
    codigo_estacion: Optional[str] = Field(None, max_length=20)
    nota: Optional[str] = Field(None, max_length=500)

@router.get("/estado")
def estado(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """
    Resumen para el panel: última corrida buena, hace cuántas horas, si está al día,
    las últimas ejecuciones y las alarmas abiertas.
    """
    repo = ClimaRepository()
    ahora = datetime.now(timezone.utc)
    ultima = repo.ultima_corrida_ok("gfs")
    horas = round((ahora - ultima).total_seconds() / 3600, 1) if ultima else None
    return {
        "modelo": "gfs",
        "ultima_corrida_ok": ultima,
        "horas_desde_ultima": horas,
        "al_dia": horas is not None and horas <= HORAS_PARA_ALARMA,
        "corrida_esperada": corrida_esperada(ahora),
        "alarmas_abiertas": repo.alarmas(solo_abiertas=True),
        "ejecuciones": repo.ejecuciones_recientes(10),
    }

@router.get("/alarmas")
def alarmas(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Historial de alarmas (abiertas, resueltas solas y atendidas)."""
    return ClimaRepository().alarmas(solo_abiertas=False, limite=50)

@router.patch("/alarmas/{alarma_id}/atender")
def atender(
    body: AtenderRequest,
    alarma_id: int = Path(..., gt=0),
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Marca la alarma como vista. No se vuelve a abrir hasta que llegue una corrida buena y falle otra."""
    if not ClimaRepository().atender_alarma(alarma_id, token_info.get("sub"), body.nota):
        raise RecursoNoEncontrado("La alarma no existe o ya fue atendida.")
    return {"mensaje": "Alarma atendida."}

@router.get("/pronostico/{codigo}")
def pronostico_municipio(
    codigo: str = Path(..., pattern=r"^\d{5}$"),
    _admin: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Pronóstico vigente de un municipio, para revisar los datos (ej. 15047 = Aquitania)."""
    return ClimaRepository().pronostico_vigente(codigo)

def _revisar_en_segundo_plano() -> None:
    candado = CandadoProceso(NOMBRE_CANDADO)
    try:
        if candado.adquirir():
            PronosticoClimaUseCase(ClimaRepository(), GfsHerbieAdapter()).revisar()
    finally:
        candado.liberar()

@router.post("/revisar", status_code=status.HTTP_202_ACCEPTED)
def revisar_ahora(background_tasks: BackgroundTasks, _admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Pide la revisión ya, sin esperar los 30 min del programador. El resultado se ve en /estado."""
    candado = CandadoProceso(NOMBRE_CANDADO)
    ocupado = not candado.adquirir()
    candado.liberar()
    if ocupado:
        raise Conflicto("Ya se está procesando un pronóstico. Revisa el estado en unos minutos.")
    background_tasks.add_task(_revisar_en_segundo_plano)
    return {"mensaje": "Revisión iniciada. Si hay una corrida nueva, tarda unos minutos."}

@router.get("/validacion")
def ultima_validacion(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """
    Último informe que compara el pronóstico con las estaciones del IDEAM y su veredicto:
    'pasa' es la condición para encender las alertas de helada.
    """
    informe = ValidacionRepository().ultima_validacion()
    if not informe:
        raise RecursoNoEncontrado("Todavía no hay informes. Corre: python -m src.jobs.validar_pronostico informe")
    for bloque in informe["resultados"].get("por_anticipacion", {}).values():
        for evento in bloque.get("eventos", {}).values():
            evento.pop("curvas", None)
    return informe

@router.get("/estaciones-municipios")
def estaciones_municipios(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Estación de referencia de cada municipio, cómo se eligió y si un admin la revisó."""
    return ValidacionRepository().asignaciones()

@router.put("/estaciones-municipios/{codigo}")
def asignar_estacion(
    body: EstacionMunicipioRequest,
    codigo: str = Path(..., pattern=r"^\d{5}$"),
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Fija a mano la estación de un municipio (o ninguna). Queda revisada: el recálculo no la cambia."""
    ValidacionUseCase(ValidacionRepository()).asignar_a_mano(
        codigo, body.codigo_estacion or None, token_info.get("sub"), body.nota)
    return {"mensaje": "Estación de referencia guardada."}

@router.post("/tareas", status_code=status.HTTP_202_ACCEPTED)
def crear_tarea(body: TareaRequest, token_info: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """
    Deja en cola una carga de historia del IDEAM, un relleno de pronósticos pasados de GFS o un
    recálculo de Mi clima. El programador la ejecuta en segundo plano en el próximo minuto.
    """
    hoy = datetime.now(timezone.utc).date()
    departamentos = sorted({d.strip().zfill(2) for d in body.departamentos or [] if d.strip()})
    validar_tarea(body.tipo, body.desde, body.hasta, hoy, departamentos)
    if departamentos:
        conocidos = {c["codigo_departamento"] for c in TareasClimaRepository().cobertura()}
        desconocidos = [d for d in departamentos if d not in conocidos]
        if desconocidos:
            raise RecursoNoEncontrado(f"Departamentos que no existen en el DIVIPOLA: {', '.join(desconocidos)}.")
    tarea_id = TareasClimaRepository().crear(body.tipo, body.desde, body.hasta, token_info.get("sub"), departamentos)
    donde = f" para {', '.join(departamentos)}" if departamentos else ""
    return {"tarea_id": tarea_id, "mensaje": f"{TIPOS[body.tipo]}{donde} en cola. Empieza en el próximo minuto."}

@router.get("/cobertura")
def cobertura(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """
    Por departamento: cuántos municipios tienen estación de referencia, cuántas estaciones hay y
    desde cuándo, y cuántos campesinos tiene. Primero los departamentos con más usuarios: así se ve
    dónde falta cargar el IDEAM.
    """
    return TareasClimaRepository().cobertura()

@router.get("/tareas")
def listar_tareas(_admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Las 20 tareas más recientes, con los pasos que ya hicieron."""
    return TareasClimaRepository().listar()

@router.post("/tareas/{tarea_id}/cancelar")
def cancelar_tarea(tarea_id: int = Path(..., gt=0), _admin: dict = Depends(requerir_roles([ROL_ADMIN]))):
    """Solo se pueden cancelar las que aún no empiezan."""
    if not TareasClimaRepository().cancelar(tarea_id):
        raise Conflicto("Solo se pueden cancelar las tareas que todavía están en cola.")
    return {"mensaje": "Tarea cancelada."}
