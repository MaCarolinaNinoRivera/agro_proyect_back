from datetime import date
from typing import List, Optional

from pydantic import BaseModel, Field

from src.adapters.inbound.http.dtos.cuentas_dto import FiadoIn

class InsumoCreate(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=100, examples=["Abono triple 15"])
    categoria: str = Field("OTRO", examples=["FERTILIZANTE"])
    unidad_medida: str = Field(..., max_length=20, description="En qué se compra", examples=["bulto"])
    contenido_por_unidad: Optional[float] = Field(None, gt=0, description="Cuánto trae", examples=[50])
    unidad_contenido: Optional[str] = Field(None, max_length=20, description="En qué se aplica", examples=["kg"])
    ultimo_precio_unitario: Optional[float] = Field(None, ge=0, examples=[85000])
    descripcion: Optional[str] = None

class InsumoUpdate(InsumoCreate):
    activo: Optional[bool] = None

class GastoCreate(BaseModel):
    categoria: str = Field(
        ..., examples=["INSUMO"],
        description="INSUMO, MANO_DE_OBRA, TRANSPORTE, EMPAQUE, OTRO o CASA (gastos de la casa: no cuentan como costo)",
    )
    precio_unitario: float = Field(..., ge=0, examples=[85000])
    cantidad: float = Field(1, gt=0, examples=[2])
    siembra_id: Optional[int] = Field(
        None, description="La siembra a la que se anota el gasto. El gasto toma el producto de la siembra.",
    )
    siembra_ids: Optional[List[int]] = Field(
        None, max_length=20,
        description="Opcional, solo al registrar: varias siembras. La cantidad se reparte entre ellas "
                    "(un bulto de abono para 3 siembras → 0,33 + 0,33 + 0,34) y se crea un gasto por siembra.",
    )
    lote_id: Optional[int] = Field(None, description="Obsoleto: los gastos nuevos se anotan a una siembra")
    producto_id: Optional[int] = Field(None, description="Obsoleto: los gastos nuevos se anotan a una siembra")
    producto_ids: Optional[List[int]] = Field(
        None, max_length=50,
        description="Obsoleto: reparto entre productos. Usa siembra_ids.",
    )
    insumo_id: Optional[int] = Field(None, description="Solo para la categoría INSUMO")
    concepto: Optional[str] = Field(None, max_length=200, examples=["Jornal de cosecha"])
    fecha: Optional[date] = Field(None, description="Por defecto, hoy")
    fiado: Optional[FiadoIn] = Field(
        None, description="Solo al registrar: «quedé debiendo». Sin fiado, «lo pagué».",
    )

class GastoAnular(BaseModel):
    motivo: str = Field(..., min_length=3, max_length=200, examples=["Lo anoté dos veces"])

class GastosASiembra(BaseModel):
    siembra_id: int
    gasto_ids: List[int] = Field(..., min_length=1, max_length=100)

class InsumoRecetaIn(BaseModel):
    insumo_id: int
    cantidad_por_unidad: float = Field(..., gt=0, examples=[2])
    unidad: str = Field(..., max_length=20, examples=["kg"])
    momento_aplicacion: str = Field("SIEMBRA", examples=["SIEMBRA"])
    notas: Optional[str] = None

class RecetaIn(BaseModel):
    unidad_siembra: str = Field("PLANTA", examples=["PLANTA"])
    rendimiento_por_unidad: Optional[float] = Field(None, gt=0, description="Ej: 1 planta → 30 papayas")
    dias_hasta_cosecha: Optional[int] = Field(None, gt=0, examples=[270])
    notas: Optional[str] = None
    insumos: List[InsumoRecetaIn] = Field(default_factory=list)
