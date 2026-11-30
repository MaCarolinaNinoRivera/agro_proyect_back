import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from src.adapters.inbound.http.dependencies import requerir_roles
from src.core.logger import logger
from src.core.secretos import obtener_secreto
from src.core.settings import get_config

router = APIRouter(prefix="/api/v1/analitica", tags=["Analitica e Inteligencia"])
SOLO_ADMIN = Depends(requerir_roles(["ADMIN"]))

@router.get("/ia-consumo/asistente")
def consumo_del_asistente(dias: int = Query(30, ge=1, le=366, description="Últimos N días"), _admin: dict = SOLO_ADMIN):
    """Llamadas, tokens y costo del asistente (chat, búsquedas y carga de documentos)."""
    url = (get_config().ASISTENTE_URL_INTERNA or "").rstrip("/")
    clave = obtener_secreto("ASISTENTE_ADMIN_API_KEY", obligatorio=False)
    if not url or not clave:
        raise HTTPException(status_code=503, detail="El consumo del asistente no está configurado "
                                                    "(faltan ASISTENTE_URL_INTERNA o ASISTENTE_ADMIN_API_KEY).")
    try:
        respuesta = httpx.get(f"{url}/admin/consumo", params={"proyecto_codigo": "agro", "dias": dias},
                              headers={"X-Admin-Key": clave}, timeout=10.0)
    except httpx.HTTPError as error:
        logger.warning("⚠️ No se pudo consultar el consumo del asistente: %s", type(error).__name__)
        raise HTTPException(status_code=503, detail="El asistente no respondió. Intenta de nuevo en un momento.")
    if respuesta.status_code != 200:
        logger.warning("⚠️ El asistente respondió %s al pedir el consumo", respuesta.status_code)
        raise HTTPException(status_code=502, detail="El asistente no entregó su consumo. Revisa su configuración.")
    return respuesta.json()
