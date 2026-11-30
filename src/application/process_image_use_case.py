from typing import Dict, Any
from src.ports.outbound.vision_model_port import VisionModelPort
from src.ports.outbound.inventory_repository_port import InventoryRepositoryPort

class ProcessImageUseCase:
    def __init__(self, vision_model: VisionModelPort, inventory_repository: InventoryRepositoryPort):
        self.vision_model = vision_model
        self.inventory_repository = inventory_repository

    def ejecutar(self, image_path: str, lote_id: int, usuario_id: str) -> Dict[str, Any]:
        """
        Procesa una imagen mediante el modelo de visión artificial,
        cuenta los objetos detectados y retorna el resumen analítico.
        """
        detecciones = self.vision_model.detectar_objetos(image_path)

        conteo_agrupado = {}
        for det in detecciones:
            objeto = det["objeto"]
            conteo_agrupado[objeto] = conteo_agrupado.get(objeto, 0) + 1

        return {
            "lote_id": lote_id,
            "total_objetos_detectados": len(detecciones),
            "conteo_agrupado": conteo_agrupado,
            "detalle_detecciones": detecciones,
            "mensaje": "Imagen analizada con éxito por visión artificial"
        }
