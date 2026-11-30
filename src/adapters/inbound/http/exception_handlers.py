import logging
from typing import Iterable, Optional

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.adapters.outbound.ai.vision_errors import ErrorModeloVision
from src.application.errors import ErrorAplicacion, NoAutorizado

logger = logging.getLogger(__name__)

PG_VIOLACION_UNICA = "23505"
PG_VIOLACION_LLAVE_FORANEA = "23503"
PG_VIOLACION_NO_NULO = "23502"
PG_VIOLACION_CHECK = "23514"
PG_TEXTO_INVALIDO = "22P02"

def _respuesta(
    status_code: int,
    error: str,
    detalles: Iterable[str],
    headers: Optional[dict] = None,
) -> JSONResponse:
    lista = [str(d) for d in detalles if d] or [error]
    return JSONResponse(
        status_code=status_code,
        content={
            "error": error,
            "detalles": lista,
            "detail": " ".join(m if m.endswith(".") else f"{m}." for m in lista),
        },
        headers=headers,
    )

async def error_aplicacion_handler(request: Request, exc: ErrorAplicacion) -> JSONResponse:
    """NoAutorizado → 401, RecursoNoEncontrado → 404, Conflicto → 409, etc."""
    headers = {"WWW-Authenticate": "Bearer"} if isinstance(exc, NoAutorizado) else None
    return _respuesta(exc.status_code, type(exc).__name__, [exc.detalle], headers)

async def error_modelo_vision_handler(request: Request, exc: ErrorModeloVision) -> JSONResponse:
    """El modelo de visión falló: el inventario NO se modificó."""
    logger.error(f"Error del modelo de visión en {request.url.path}: {exc}")
    return _respuesta(502, "Error del modelo de visión", [str(exc)])

async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detalle = exc.detail
    headers = getattr(exc, "headers", None)

    if isinstance(detalle, dict):
        return _respuesta(
            exc.status_code,
            detalle.get("error", "Error en la solicitud"),
            detalle.get("detalles") or [detalle.get("detail", "")],
            headers,
        )

    detalles = detalle if isinstance(detalle, list) else [detalle]
    return _respuesta(exc.status_code, "Error en la solicitud", detalles, headers)

async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    detalles = []
    for error in exc.errors():
        ubicacion = error.get("loc") or []
        campo = ubicacion[-1] if ubicacion else "desconocido"
        mensaje = str(error.get("msg", "")).removeprefix("Value error, ")
        detalles.append(f"Campo '{campo}': {mensaje}")

    return _respuesta(422, "Error de validación en los datos de entrada", detalles)

async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
    return _respuesta(400, "Error de validación de negocio", [str(exc)])

async def db_exception_handler(request: Request, exc: DBAPIError) -> JSONResponse:
    """
    Traduce los errores de PostgreSQL a mensajes claros.
    El detalle técnico va solo al log: nunca se envía al cliente (podría
    revelar nombres de tablas, columnas o datos).
    """
    original = getattr(exc, "orig", None)
    codigo = getattr(original, "pgcode", None)
    mensaje_bd = str(original or exc).lower()
    logger.error(f"Error de base de datos en {request.method} {request.url.path} [{codigo}]: {original or exc}")

    if codigo == PG_VIOLACION_UNICA:
        if "uq_productos_usuario_nombre" in mensaje_bd:
            return _respuesta(409, "Registro duplicado", ["Ya tienes un producto con ese nombre."])
        if "email" in mensaje_bd:
            return _respuesta(409, "Registro duplicado", ["El correo electrónico ya está registrado."])
        if "producto_lote_unico" in mensaje_bd:
            return _respuesta(409, "Registro duplicado", ["Ese producto ya está registrado en el lote."])
        return _respuesta(409, "Registro duplicado", ["Ya existe un registro con esos datos."])

    if codigo == PG_VIOLACION_LLAVE_FORANEA:
        if "is still referenced" in mensaje_bd:
            return _respuesta(
                409,
                "No se puede eliminar",
                ["El registro tiene información asociada (inventario, movimientos o análisis)."],
            )
        return _respuesta(400, "Referencia inválida", ["El producto, lote o usuario relacionado no existe."])

    if codigo == PG_VIOLACION_NO_NULO:
        return _respuesta(400, "Datos incompletos", ["Falta un campo obligatorio."])

    if codigo == PG_VIOLACION_CHECK:
        return _respuesta(400, "Datos inválidos", ["Un valor no está permitido (revisa el tipo o el motivo)."])

    if codigo == PG_TEXTO_INVALIDO or "invalid input syntax" in mensaje_bd:
        return _respuesta(400, "Formato inválido", ["Un identificador no tiene el formato correcto."])

    return _respuesta(500, "Error de base de datos", ["No se pudo completar la operación. Intenta nuevamente."])

async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Último recurso: registra el error completo y responde un 500 sin detalles internos."""
    logger.exception(f"Error no controlado en {request.method} {request.url.path}: {exc}")
    return _respuesta(500, "Error interno", ["Ocurrió un error inesperado. Intenta nuevamente."])
