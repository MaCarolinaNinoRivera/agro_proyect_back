import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

@dataclass(frozen=True)
class Password:
    """
    Objeto de valor inmutable que encapsula la regla de negocio 
    de una contraseña segura (mínimo 8 caracteres, mayúscula, minúscula, número y carácter especial).
    """
    valor: str

    def __post_init__(self):
        if not isinstance(self.valor, str):
            raise ValueError("La contraseña debe ser una cadena de texto.")
        if len(self.valor) < 8:
            raise ValueError("La contraseña debe tener una longitud mínima de 8 caracteres.")
        if not re.search(r"[A-Z]", self.valor):
            raise ValueError("La contraseña debe contener al menos una letra mayúscula.")
        if not re.search(r"[a-z]", self.valor):
            raise ValueError("La contraseña debe contener al menos una letra minúscula.")
        if not re.search(r"\d", self.valor):
            raise ValueError("La contraseña debe contener al menos un número.")
        if not re.search(r"[@$!%*?&._\-#]", self.valor):
            raise ValueError("La contraseña debe contener al menos un carácter especial (ej. @, $, !, %, *, ?, &, _, -, #).")

    def __str__(self) -> str:
        return self.valor

@dataclass
class Rol:
    id: Optional[int] = None
    nombre: str = ""
    descripcion: Optional[str] = None

CLIMAS_FINCA = ("frio", "templado", "caliente")

@dataclass
class Usuario:
    id: Optional[str] = None
    nombre: str = ""
    email: str = ""
    password_hash: str = ""
    rol_id: Optional[int] = None
    ciudad_id: Optional[int] = None
    activo: bool = True
    creado_en: Optional[datetime] = None
    municipio_codigo: Optional[str] = None
    clima_finca: Optional[str] = None
    municipio_confirmado_en: Optional[datetime] = None
