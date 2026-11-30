from typing import List

from fastapi import APIRouter, HTTPException, Path, Response, status

from src.adapters.inbound.http.dtos.geo_dto import DepartamentoResponse, MunicipioResponse
from src.adapters.outbound.database.geo_repository import GeoRepository

router = APIRouter(prefix="/api/v1/geo", tags=["Ubicación"])

CACHE_CONTROL = "public, max-age=86400"

def _municipio_a_respuesta(m) -> MunicipioResponse:
    return MunicipioResponse(
        codigo=m.codigo,
        nombre=m.nombre,
        departamento_codigo=m.departamento_codigo,
        departamento=m.departamento,
        piso_termico=m.piso_termico,
        altitud_m=m.altitud_m,
    )

@router.get("/departamentos", response_model=List[DepartamentoResponse])
def listar_departamentos(response: Response):
    """Los 33 departamentos (incluye Bogotá, D.C.), en orden alfabético."""
    response.headers["Cache-Control"] = CACHE_CONTROL
    return [DepartamentoResponse(codigo=d.codigo, nombre=d.nombre) for d in GeoRepository().listar_departamentos()]

@router.get("/departamentos/{codigo}/municipios", response_model=List[MunicipioResponse])
def listar_municipios(
    response: Response,
    codigo: str = Path(..., pattern=r"^\d{2}$", description="Código DIVIPOLA del departamento, ej. 15"),
):
    """Municipios de un departamento, en orden alfabético."""
    municipios = GeoRepository().listar_municipios(codigo)
    if not municipios:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "No encontrado", "detalles": [f"No existe el departamento {codigo}."]},
        )
    response.headers["Cache-Control"] = CACHE_CONTROL
    return [_municipio_a_respuesta(m) for m in municipios]
