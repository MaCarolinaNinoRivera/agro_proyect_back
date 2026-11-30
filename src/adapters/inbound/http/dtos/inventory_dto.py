from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field

from src.adapters.inbound.http.dtos.cuentas_dto import FiadoIn

TipoMovimiento = Literal["ENTRADA", "SALIDA", "AJUSTE"]

MotivoMovimiento = Literal[
    "COMPRA",
    "COSECHA",
    "DEVOLUCION",
    "VENTA",
    "CONSUMO_PROPIO",
    "MERMA",
    "VENCIMIENTO",
    "ROBO_PERDIDA",
    "TRASLADO_SALIDA",
    "TRASLADO_ENTRADA",
    "AJUSTE_CONTEO_IA",
    "AJUSTE_MANUAL",
    "AJUSTE_INVENTARIO",
    "OTRO",
]

class ProductoCreate(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=100)
    categoria: Optional[str] = Field(None, max_length=50)
    unidad_medida: str = Field(..., min_length=1, max_length=20)
    descripcion: Optional[str] = None
    peso_promedio_kg: Optional[float] = Field(None, gt=0)

class ProductoUpdate(BaseModel):
    nombre: Optional[str] = Field(None, min_length=1, max_length=100)
    categoria: Optional[str] = Field(None, max_length=50)
    unidad_medida: Optional[str] = Field(None, min_length=1, max_length=20)
    descripcion: Optional[str] = None
    peso_promedio_kg: Optional[float] = Field(None, gt=0)

class MovimientoCreate(BaseModel):
    """El usuario NO va aquí: el backend lo toma del token."""

    producto_id: int = Field(..., gt=0)
    lote_id: int = Field(..., gt=0)
    tipo_movimiento: TipoMovimiento
    motivo_movimiento: MotivoMovimiento
    cantidad: float = Field(..., gt=0)
    precio_unitario: Optional[float] = Field(None, ge=0, examples=[3000])
    detalles: Optional[Dict[str, Any]] = None
    siembra_id: Optional[int] = Field(
        None, gt=0,
        description="Solo cosechas y ventas. Si NO se envía, la app busca la siembra del producto; "
                    "si se envía null, el movimiento queda sin siembra (general de la finca).",
    )
    fiado: Optional[FiadoIn] = Field(
        None, description="Solo ventas, con precio: «me quedó debiendo». Sin fiado, «me pagó todo».",
    )

class MovimientoUpdate(BaseModel):
    """Corrige el motivo (y el precio, si es venta, compra o devolución)."""
    motivo_movimiento: Optional[MotivoMovimiento] = None
    precio_unitario: Optional[float] = Field(None, ge=0)
    detalles: Optional[Dict[str, Any]] = None

class MovimientoSiembra(BaseModel):
    """La siembra de una cosecha o una venta; null la deja sin siembra."""
    siembra_id: Optional[int] = Field(None, gt=0)

class MovimientoAnular(BaseModel):
    motivo: str = Field(..., min_length=3, max_length=200, examples=["Lo anoté dos veces"])

class LoteFincaCreate(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=100)
    ubicacion_descripcion: Optional[str] = None

class LoteFincaUpdate(BaseModel):
    nombre: Optional[str] = Field(None, min_length=1, max_length=100)
    ubicacion_descripcion: Optional[str] = None

class InventarioActualCreate(BaseModel):
    producto_id: int = Field(..., gt=0)
    lote_id: int = Field(..., gt=0)
    cantidad_actual: float = Field(0.0, ge=0)
    umbral_minimo: float = Field(0.0, ge=0)

class InventarioActualUpdate(BaseModel):
    cantidad_actual: float = Field(..., ge=0)
    umbral_minimo: float = Field(..., ge=0)
