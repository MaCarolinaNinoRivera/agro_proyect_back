from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

class FiadoIn(BaseModel):
    """
    "Me quedó debiendo" (en una venta) o "quedé debiendo" (en un gasto).
    Si no se envía, la venta o el gasto se pagó completo.
    """

    persona: str = Field(..., min_length=1, max_length=100, examples=["Juan"],
                         description="Quién debe (o a quién se le debe). Se reutiliza si ya existe.")
    pagado_ahora: float = Field(0, ge=0, examples=[80000], description="Lo que se pagó en el momento")
    fecha_limite: Optional[date] = Field(None, description="Opcional: cuándo quedó de pagar")
    nota: Optional[str] = Field(None, max_length=200)

class AbonoIn(BaseModel):
    valor: float = Field(..., gt=0, examples=[50000])
    fecha: Optional[date] = Field(None, description="Por defecto, hoy")
    nota: Optional[str] = Field(None, max_length=200)

class AbonoAnular(BaseModel):
    motivo: str = Field(..., min_length=3, max_length=200, examples=["Lo anoté dos veces"])
