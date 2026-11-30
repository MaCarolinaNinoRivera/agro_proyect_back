from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.piloto_repository import PostgresPilotoRepository
from src.application.piloto_use_cases import PilotoUseCases

router = APIRouter(prefix="/api/v1/admin/piloto", tags=["Administración · Piloto"])

def solo_admin(usuario_id: str = Depends(obtener_usuario_id_actual)) -> str:
    """
    ⚠️ Si tus rutas de administración (las del modelo) ya usan una dependencia que exige el rol
    ADMIN, reemplaza esta función por esa: es la fuente de verdad de los permisos.
    Esta versión supone seguridad.roles unida por usuarios.rol_id. Si el esquema es otro, la consulta
    falla y la ruta responde con error (falla cerrada: nunca queda abierta a cualquiera).
    """
    with get_engine().connect() as c:
        rol = c.execute(text("""
            SELECT upper(r.nombre) FROM seguridad.usuarios u JOIN seguridad.roles r ON r.id = u.rol_id
            WHERE u.id = :u;
        """), {"u": usuario_id}).scalar()
    if rol not in ("ADMIN", "ADMINISTRADOR"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo para administradores.")
    return usuario_id

def get_piloto_use_cases() -> PilotoUseCases:
    return PilotoUseCases(PostgresPilotoRepository())

class CohorteIn(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=120, examples=["Ipiales, noviembre 2026"])
    fecha_inicio: date
    semanas: int = Field(3, ge=1, le=12)
    meta_pct: float = Field(40, gt=0, le=100)
    notas: Optional[str] = Field(None, max_length=2000)

class ParticipanteIn(BaseModel):
    usuario_id: str
    municipio: Optional[str] = Field(None, max_length=100)

class RetiroIn(BaseModel):
    motivo: Optional[str] = Field(None, max_length=500)

@router.get("")
def listar(_: str = Depends(solo_admin), casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    return casos.cohortes()

@router.post("", status_code=status.HTTP_201_CREATED)
def crear(datos: CohorteIn, _: str = Depends(solo_admin), casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    return casos.crear_cohorte(datos.nombre, datos.fecha_inicio, datos.semanas, datos.meta_pct, datos.notas)

@router.get("/usuarios")
def buscar_usuarios(q: str = Query(..., min_length=2, max_length=100), _: str = Depends(solo_admin),
                    casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    return casos.buscar_usuarios(q)

@router.get("/{cohorte_id}")
def resumen(cohorte_id: int, _: str = Depends(solo_admin), casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    """Las semanas del piloto, cada participante con sus semanas activas, y el veredicto frente a la meta."""
    return casos.resumen(cohorte_id)

@router.post("/{cohorte_id}/participantes", status_code=status.HTTP_201_CREATED)
def agregar(cohorte_id: int, datos: ParticipanteIn, _: str = Depends(solo_admin),
            casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    return casos.agregar(cohorte_id, datos.usuario_id, datos.municipio)

@router.post("/{cohorte_id}/participantes/{usuario_id}/retirar")
def retirar(cohorte_id: int, usuario_id: str, datos: RetiroIn, _: str = Depends(solo_admin),
            casos: PilotoUseCases = Depends(get_piloto_use_cases)):
    return casos.retirar(cohorte_id, usuario_id, datos.motivo)
