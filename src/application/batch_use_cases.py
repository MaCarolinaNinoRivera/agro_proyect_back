from typing import Any, Dict, List, Optional

from src.application.errors import OperacionFallida, RecursoNoEncontrado
from src.domain.inventory_entities import LoteFinca
from src.ports.outbound.batch_repository_port import BatchRepositoryPort

class BatchUseCases:
    """Lotes de finca de cada usuario."""

    def __init__(self, lotes: BatchRepositoryPort):
        self.lotes = lotes

    def crear_lote_finca(
        self, nombre: str, ubicacion_descripcion: Optional[str] = None, usuario_id: Optional[str] = None
    ) -> Dict[str, Any]:
        lote = LoteFinca(id=None, nombre=nombre, ubicacion_descripcion=ubicacion_descripcion, usuario_id=usuario_id)
        return {"mensaje": "Lote de finca creado con éxito", "lote": self.lotes.guardar_lote_finca(lote)}

    def obtener_lotes_finca(self, usuario_id: Optional[str] = None) -> List[LoteFinca]:
        return self.lotes.obtener_todos_los_lotes_finca(usuario_id)

    def obtener_lote_finca_por_id(self, lote_id: int, usuario_id: Optional[str] = None) -> LoteFinca:
        """También sirve para validar que el lote es del usuario (404 si no)."""
        lote = self.lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        if not lote:
            raise RecursoNoEncontrado("Lote de finca no encontrado")
        return lote

    def actualizar_lote_finca(
        self, lote_id: int, nombre: str, ubicacion_descripcion: Optional[str], usuario_id: Optional[str] = None
    ) -> LoteFinca:
        existente = self.obtener_lote_finca_por_id(lote_id, usuario_id)
        lote = LoteFinca(
            id=lote_id, nombre=nombre, ubicacion_descripcion=ubicacion_descripcion, usuario_id=existente.usuario_id
        )
        actualizado = self.lotes.actualizar_lote_finca(lote)
        if not actualizado:
            raise OperacionFallida("No se pudo actualizar el lote de finca")
        return actualizado

    def eliminar_lote_finca(self, lote_id: int, usuario_id: Optional[str] = None) -> dict:
        self.obtener_lote_finca_por_id(lote_id, usuario_id)
        if not self.lotes.eliminar_lote_finca(lote_id, usuario_id):
            raise OperacionFallida("No se pudo eliminar el lote de finca")
        return {"mensaje": "Lote de finca eliminado con éxito"}
