from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

class SiembraCrear(BaseModel):
    producto_id: int
    fecha_siembra: Optional[date] = Field(None, description="Si no se envía, hoy.")
    terreno: Optional[str] = Field(None, max_length=100, description="Dónde se sembró, en palabras del campesino.")
    notas: Optional[str] = Field(None, max_length=500)

class SiembraActualizar(BaseModel):
    fecha_siembra: Optional[date] = None
    terreno: Optional[str] = Field(None, max_length=100)
    notas: Optional[str] = Field(None, max_length=500)

class SiembraCerrar(BaseModel):
    fecha_cierre: Optional[date] = Field(None, description="Si no se envía, hoy.")

class Anular(BaseModel):
    """Cuerpo para anular un gasto o un movimiento."""

    motivo: str = Field(..., min_length=3, max_length=200)
