from fastapi import APIRouter, Depends, Path

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual, requerir_roles
from src.adapters.outbound.database.mi_clima_repository import MiClimaRepository
from src.application.errors import RecursoNoEncontrado
from src.application.mi_clima_use_case import ATRIBUCION, MiClimaUseCase, frases

router = APIRouter(prefix="/api/v1/clima", tags=["Mi clima"])

@router.get("/mi-clima")
def mi_clima(usuario_id: str = Depends(obtener_usuario_id_actual)):
    """
    La tarjeta "Mi clima" del municipio de la finca: anoche, esta semana, próximos días y lo
    normal del mes, en frases listas para mostrar, más los datos para el detalle.
    Se precalcula cada mañana; leerla no consulta ninguna fuente externa.
    """
    return MiClimaUseCase(MiClimaRepository()).para_usuario(usuario_id)

@router.get("/municipios/{codigo}")
def clima_de_municipio(
    codigo: str = Path(..., pattern=r"^\d{5}$"),
    _admin: dict = Depends(requerir_roles(["ADMIN"])),
):
    """Lo mismo que ve un campesino de ese municipio (para revisar desde el panel)."""
    repo = MiClimaRepository()
    r = repo.resumen(codigo)
    if not r:
        raise RecursoNoEncontrado("No hay resumen de clima para ese municipio.")
    from datetime import datetime, timezone
    return {"disponible": True, "municipio": r["municipio"].title(), "codigo_divipola": codigo,
            "frases": frases(r, repo.oni_actual(), datetime.now(timezone.utc)), "datos": r, "atribucion": ATRIBUCION}
