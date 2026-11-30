from typing import Any, Optional, Protocol

from src.core.logger import logger

PROVEEDORES_LOCALES = {"ultralytics", "local", "yolo"}

class RegistroConsumo(Protocol):
    """Lo que necesita este módulo del repositorio de consumo de IA."""

    def registrar_consumo(
        self, operacion: str, modelo: str, proveedor: str, telemetry: dict,
        metadata: Optional[dict] = None, usuario_id: Optional[str] = None,
        costo_estimado: Optional[float] = None,
    ) -> None: ...

def registrar_consumo_vision(
    consumo: RegistroConsumo,
    modelo_vision: Any,
    proveedor: str,
    nombre_modelo: str,
    lote_id: int,
    filename: str,
    total_objetos: int,
    duracion: float,
    usuario_id: Optional[str] = None,
) -> None:
    """Toma los datos reales que dejó el adaptador (last_*) y los guarda."""
    es_local = proveedor.lower() in PROVEEDORES_LOCALES

    prompt = getattr(modelo_vision, "last_prompt_tokens", None)
    salida = getattr(modelo_vision, "last_output_tokens", None)
    total = getattr(modelo_vision, "last_total_tokens", None)

    costo = 0.0 if es_local else getattr(modelo_vision, "last_costo_estimado", None)
    consumo.registrar_consumo(
        usuario_id=usuario_id,
        costo_estimado=costo,
        operacion="procesar_imagen_vision_workflow",
        modelo=nombre_modelo,
        proveedor=proveedor,
        telemetry={
            "prompt_tokens": prompt or 0,
            "output_tokens": salida or 0,
            "total_tokens": total or (prompt or 0) + (salida or 0),
            "calls": 1,
        },
        metadata={
            "duration_seconds": round(duracion, 2),
            "duracion_modelo_segundos": getattr(modelo_vision, "last_duracion_modelo", None),
            "tokens_reales": prompt is not None,
            "lote_id": lote_id,
            "filename": filename,
            "objetos_detectados": total_objetos,
            "creditos_estimados": 0.0 if es_local else getattr(modelo_vision, "last_costo_estimado", None),
            "tipo_consumo": "Inferencia Local" if es_local else "Cloud API Inference",
        },
    )
    logger.info("📊 Consumo del modelo de visión registrado.")
