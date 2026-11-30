from typing import Dict, List, Protocol, Sequence, Tuple

class ElevacionPort(Protocol):
    """Altitud del terreno en una coordenada (modelo digital de elevación)."""

    fuente: str

    def altitudes(self, puntos: Sequence[Tuple[str, float, float]]) -> Tuple[Dict[str, float], List[str]]:
        """Recibe (clave, latitud, longitud). Devuelve {clave: metros} y las claves sin dato."""
        ...
