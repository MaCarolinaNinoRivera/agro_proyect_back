import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

_PARTICULAS = {"de", "del", "la", "las", "los", "y", "e", "el"}

def normalizar(texto: Optional[str]) -> str:
    """'BOGOTÁ, D.C.' → 'BOGOTA D C'. Sin tildes, mayúsculas, solo letras, números y espacios. Para cruces."""
    if not texto:
        return ""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", sin_tildes.upper())).strip()

def fragmento_busqueda(nombre_departamento: str) -> str:
    """
    El IDEAM escribe los departamentos a veces con tilde y a veces sin ella ("BOYACÁ", "Boyaca").
    Para buscarlos con LIKE se usa el tramo más largo SIN letras con tilde:
    BOYACÁ → "BOYAC" · QUINDÍO → "QUIND" · CÓRDOBA → "RDOBA" · NARIÑO → "NARI".
    """
    tramos = re.split(r"[^A-Z ]", nombre_departamento.upper())
    mejor = max((t.strip() for t in tramos), key=len, default="")
    return mejor if len(mejor) >= 4 else normalizar(nombre_departamento)

def nombre_para_mostrar(nombre_dane: str) -> str:
    """
    El DIVIPOLA publica los nombres en mayúsculas: 'SAN JOSÉ DE CÚCUTA', 'BOGOTÁ, D.C.'.
    Para la app: 'San José de Cúcuta', 'Bogotá, D.C.'. La primera palabra siempre va con mayúscula.
    """
    palabras = nombre_dane.strip().title().split(" ")
    return " ".join(
        p if i == 0 or p.lower() not in _PARTICULAS else p.lower()
        for i, p in enumerate(palabras)
    )

@dataclass(frozen=True)
class Departamento:
    codigo: str
    nombre: str

@dataclass(frozen=True)
class Municipio:
    codigo: str
    nombre: str
    departamento_codigo: str
    departamento: str
    piso_termico: Optional[str] = None
    altitud_m: Optional[Decimal] = None
    ciudad_sipsa_cercana_id: Optional[int] = None
    distancia_ciudad_sipsa_km: Optional[Decimal] = None

    @property
    def nombre_completo(self) -> str:
        """'Tunja, Boyacá'. Para Bogotá no repite: 'Bogotá, D.C.'."""
        if self.nombre == self.departamento:
            return self.nombre
        return f"{self.nombre}, {self.departamento}"
