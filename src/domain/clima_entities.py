from dataclasses import dataclass
from typing import Dict, Optional

@dataclass(frozen=True)
class Campo:
    """Un mensaje del modelo reducido a los puntos de los municipios, con unidades ya convertidas."""
    variable: str
    tipo: str
    inicio_h: int
    fin_h: int
    valores: Dict[str, float]

GRADIENTE_C_POR_M = -0.0065

def corregir_por_altitud(
    temperatura_c: float,
    altitud_municipio_m: Optional[float],
    altitud_celda_m: Optional[float],
) -> Optional[float]:
    """
    Temperatura llevada a la altitud del municipio. Si el municipio está 500 m más alto que
    la celda del modelo, queda 3,25 °C más fría. Sin alguna de las dos altitudes, no se corrige.
    """
    if altitud_municipio_m is None or altitud_celda_m is None:
        return None
    return temperatura_c + GRADIENTE_C_POR_M * (float(altitud_municipio_m) - float(altitud_celda_m))
