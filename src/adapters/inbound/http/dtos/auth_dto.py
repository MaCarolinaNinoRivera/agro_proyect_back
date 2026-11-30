from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field

PATRON_MUNICIPIO = r"^\d{5}$"

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class UsuarioBase(BaseModel):
    """Campos comunes para crear un usuario."""

    nombre: str = Field(..., min_length=3, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72)
    ciudad_id: Optional[int] = Field(None, gt=0)
    municipio_codigo: Optional[str] = Field(None, pattern=PATRON_MUNICIPIO)

class UsuarioCreate(UsuarioBase):
    """
    POST /auth/usuarios (solo ADMIN): puede elegir el rol. La contraseña es OPCIONAL: sin ella, la
    cuenta queda inactiva y al usuario le llega un correo para crear la suya y activarla.
    """

    password: Optional[str] = Field(None, min_length=8, max_length=72)
    rol_id: int = Field(..., gt=0)

class RegistroPublico(UsuarioBase):
    """
    POST /auth/registro (abierto): NO tiene rol_id.
    El backend siempre asigna USUARIO. Si alguien envía rol_id → 422.
    """

    model_config = ConfigDict(extra="forbid")

class UsuarioUpdate(BaseModel):
    nombre: Optional[str] = Field(None, min_length=3, max_length=100)
    rol_id: Optional[int] = Field(None, gt=0)
    activo: Optional[bool] = None
    ciudad_id: Optional[int] = Field(None, gt=0)

class UbicacionRequest(BaseModel):
    """
    PUT /auth/me/ubicacion: el campesino confirma o cambia el municipio de su finca.
    clima_finca es opcional y se puede enviar después.
    """

    model_config = ConfigDict(extra="forbid")

    municipio_codigo: str = Field(..., pattern=PATRON_MUNICIPIO)
    clima_finca: Optional[Literal["frio", "templado", "caliente"]] = None

class UsuarioResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    nombre: str
    email: str
    rol_id: Optional[int]
    rol_nombre: Optional[str] = None
    ciudad_id: Optional[int]
    ciudad_nombre: Optional[str] = None
    municipio_codigo: Optional[str] = None
    municipio_nombre: Optional[str] = None
    clima_finca: Optional[str] = None
    municipio_confirmado_en: Optional[datetime] = None
    activo: bool

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    nueva_password: str = Field(..., min_length=8, max_length=72)

class ActivarCuentaRequest(BaseModel):
    """El usuario nuevo crea su contraseña con el token del correo de activación."""
    token: str = Field(..., min_length=16, max_length=256)
    password: str = Field(..., min_length=8, max_length=72)
