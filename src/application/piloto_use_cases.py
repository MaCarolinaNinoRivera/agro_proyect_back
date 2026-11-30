from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.domain.piloto import resumir

ZONA = ZoneInfo("America/Bogota")

def hoy_colombia() -> date:
    from datetime import datetime
    return datetime.now(ZONA).date()

class PilotoUseCases:
    def __init__(self, repo):
        self.repo = repo

    def cohortes(self) -> List[dict]:
        return self.repo.cohortes()

    def crear_cohorte(self, nombre: str, fecha_inicio: date, semanas: int = 3, meta_pct: float = 40,
                      notas: Optional[str] = None) -> dict:
        if not nombre.strip():
            raise DatosInvalidos("Ponle un nombre al piloto (por ejemplo, el municipio).")
        cohorte_id = self.repo.crear_cohorte(nombre.strip(), fecha_inicio, semanas, meta_pct, notas)
        return self.repo.cohorte(cohorte_id)

    def resumen(self, cohorte_id: int, hoy: Optional[date] = None) -> Dict[str, Any]:
        cohorte = self.repo.cohorte(cohorte_id)
        if not cohorte:
            raise RecursoNoEncontrado("Ese piloto no existe.")
        hoy = hoy or hoy_colombia()
        inicio = cohorte["fecha_inicio"]
        fin = inicio + timedelta(weeks=cohorte["semanas"], days=-1)
        participantes = self.repo.participantes(cohorte_id)
        actividad = self.repo.actividad([p["usuario_id"] for p in participantes], inicio, fin)
        return {"cohorte": {**cohorte, "fecha_fin": fin}, "hoy": hoy,
                **resumir(participantes, actividad, inicio, cohorte["semanas"], cohorte["meta_pct"], hoy)}

    def buscar_usuarios(self, texto: str) -> List[dict]:
        if len(texto.strip()) < 2:
            return []
        return self.repo.buscar_usuarios(texto)

    def agregar(self, cohorte_id: int, usuario_id: str, municipio: Optional[str] = None) -> dict:
        if not self.repo.cohorte(cohorte_id):
            raise RecursoNoEncontrado("Ese piloto no existe.")
        self.repo.agregar(cohorte_id, usuario_id, (municipio or "").strip() or None, hoy_colombia())
        return {"mensaje": "Participante agregado."}

    def retirar(self, cohorte_id: int, usuario_id: str, motivo: Optional[str] = None) -> dict:
        if not self.repo.retirar(cohorte_id, usuario_id, (motivo or "").strip() or None, hoy_colombia()):
            raise RecursoNoEncontrado("Ese participante no está activo en este piloto.")
        return {"mensaje": "Participante retirado. Su historia sigue contando en las semanas en que participó."}
