import os
from dotenv import load_dotenv

load_dotenv()

from src.core import settings

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.adapters.inbound.http.analytics_routes import router as analytics_router
from src.adapters.inbound.http.auth_routes import router as auth_router
from src.adapters.inbound.http.batch_routes import router as batch_router
from src.adapters.inbound.http.costos_routes import gastos_router, insumos_router, recetas_router
from src.adapters.inbound.http.exception_handlers import (
    db_exception_handler,
    error_aplicacion_handler,
    error_modelo_vision_handler,
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
    value_error_handler,
)
from src.adapters.inbound.http.inventory_routes import router as inventory_router
from src.adapters.inbound.http.movement_routes import router as movement_router
from src.adapters.inbound.http.product_routes import router as product_router
from src.adapters.inbound.http.mercado_routes import router as mercado_router
from src.adapters.inbound.http.pronosticos_routes import router as pronosticos_router
from src.adapters.inbound.http.ml_routes import router as ml_router
from src.adapters.inbound.http.visual_routes import router as visual_router
from src.adapters.inbound.http.primeros_pasos_routes import router as primeros_pasos_router
from src.adapters.inbound.http.asistente_routes import router as asistente_router
from src.adapters.inbound.http.siembras_routes import router as siembras_router
from src.adapters.inbound.http.cuentas_routes import router as cuentas_router
from src.adapters.inbound.http.lecciones_routes import router as lecciones_router
from src.adapters.inbound.http.alertas_routes import router as alertas_router
from src.adapters.inbound.http.piloto_routes import router as piloto_router
from src.adapters.inbound.http.geo_routes import router as geo_router
from src.adapters.inbound.http.geo_admin_routes import router as geo_admin_router
from src.adapters.inbound.http.clima_admin_routes import router as clima_admin_router
from src.adapters.inbound.http.clima_routes import router as clima_router

from src.adapters.outbound.ai.vision_errors import ErrorModeloVision
from src.application.errors import ErrorAplicacion

ES_PRODUCCION = os.getenv("ENTORNO", "desarrollo") == "produccion"

app = FastAPI(
    title="Agro Inventory & Security API",
    version="1.0.0",
    docs_url=None if ES_PRODUCCION else "/docs",
    redoc_url=None if ES_PRODUCCION else "/redoc",
    openapi_url=None if ES_PRODUCCION else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8081",
        "http://192.168.1.8:8081",
        "http://localhost:19006",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(ErrorAplicacion, error_aplicacion_handler)
app.add_exception_handler(ErrorModeloVision, error_modelo_vision_handler)
app.add_exception_handler(ValueError, value_error_handler)
app.add_exception_handler(DBAPIError, db_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

app.include_router(auth_router)
app.include_router(product_router)
app.include_router(batch_router)
app.include_router(inventory_router)
app.include_router(movement_router)
app.include_router(analytics_router)
app.include_router(gastos_router)
app.include_router(insumos_router)
app.include_router(recetas_router)
app.include_router(mercado_router)
app.include_router(pronosticos_router)
app.include_router(ml_router)
app.include_router(visual_router)
app.include_router(primeros_pasos_router)
app.include_router(asistente_router)
app.include_router(siembras_router)
app.include_router(cuentas_router)
app.include_router(lecciones_router)
app.include_router(alertas_router)
app.include_router(piloto_router)
app.include_router(geo_router)
app.include_router(geo_admin_router)
app.include_router(clima_admin_router)
app.include_router(clima_router)

@app.get("/")
def root():
    return {"mensaje": "API de Agro Inventario funcionando correctamente"}

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
