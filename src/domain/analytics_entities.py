from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional, Dict, Any

@dataclass
class TendenciaProducto:
    id: Optional[int]
    producto_id: int
    lote_id: Optional[int]
    periodo_inicio: date
    periodo_fin: date
    total_salidas: float = 0.0
    total_entradas: float = 0.0
    tendencia_porcentaje: Optional[float] = None
    demanda_promedio_diaria: float = 0.0
    demanda_proyectada: float = 0.0
    dias_proyeccion: int = 7
    stock_actual: Optional[float] = None
    dias_estimados_agotamiento: Optional[float] = None
    nivel_confianza: str = "BAJA"
    metadata_clima_contexto: Dict[str, Any] = field(default_factory=dict)
    calculado_en: Optional[datetime] = None

@dataclass
class RecomendacionInteligente:
    id: Optional[int]
    usuario_id: str
    tipo: str
    titulo: str
    mensaje: str
    datos_soporte: Optional[Dict[str, Any]] = None
    leido: bool = False
    creado_en: Optional[datetime] = None
    producto_id: Optional[int] = None
    lote_id: Optional[int] = None
    prioridad: str = "MEDIA"
