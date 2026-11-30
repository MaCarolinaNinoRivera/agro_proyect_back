from typing import Optional
from pydantic import BaseModel

class DepartamentoResponse(BaseModel):
    codigo: str
    nombre: str

class MunicipioResponse(BaseModel):
    codigo: str
    nombre: str
    departamento_codigo: str
    departamento: str
    piso_termico: Optional[str] = None
    altitud_m: Optional[float] = None
