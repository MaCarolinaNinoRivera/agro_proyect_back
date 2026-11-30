from datetime import datetime
from typing import List, Protocol, Sequence, Tuple

from src.domain.clima_entities import Campo

class PasoNoDisponible(Exception):
    """Algún archivo de la corrida todavía no está publicado o no se pudo descargar."""

class PronosticoMeteorologicoPort(Protocol):
    modelo: str

    def disponible(self, corrida: datetime, paso_h: int) -> bool:
        """¿Ya está publicado el archivo de esa hora de pronóstico?"""
        ...

    def leer_corrida(
        self, corrida: datetime, pasos_h: Sequence[int], puntos: Sequence[Tuple[str, float, float]]
    ) -> List[Campo]:
        """Campos de todos los pasos, reducidos a los puntos (codigo, lat, lon). Lanza PasoNoDisponible."""
        ...

    def limpiar(self, dias: int) -> int:
        """Borra archivos temporales de más de `dias` días. Devuelve cuántos borró."""
        ...
