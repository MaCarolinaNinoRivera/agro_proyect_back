from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from src.domain.siembras_entities import admite_siembra
from src.domain.value_objects import (
    CantidadInventario,
    CantidadMovimiento,
    MotivoMovimiento,
    TipoMovimiento,
    UmbralAlerta,
)

class StockInsuficiente(ValueError):
    """Se intentó sacar más producto del que hay en el lote."""

    def __init__(self, disponible: float, solicitado: float):
        super().__init__(f"Stock insuficiente: hay {disponible} y se intentó sacar {solicitado}.")
        self.disponible = disponible
        self.solicitado = solicitado

def _texto_obligatorio(valor: Optional[str], campo: str) -> str:
    limpio = (valor or "").strip()
    if not limpio:
        raise ValueError(f"El campo '{campo}' es obligatorio.")
    return limpio

@dataclass
class Producto:
    id: Optional[int]
    nombre: str
    categoria: str
    unidad_medida: str
    descripcion: Optional[str] = None
    usuario_id: Optional[str] = None
    peso_promedio_kg: Optional[float] = None

    def __post_init__(self):
        self.nombre = _texto_obligatorio(self.nombre, "nombre")
        if self.peso_promedio_kg is not None:
            self.peso_promedio_kg = float(self.peso_promedio_kg)
            if self.peso_promedio_kg <= 0:
                raise ValueError("El peso promedio debe ser mayor que cero.")

@dataclass
class LoteFinca:
    id: Optional[int]
    nombre: str
    ubicacion_descripcion: Optional[str] = None
    usuario_id: Optional[str] = None

    def __post_init__(self):
        self.nombre = _texto_obligatorio(self.nombre, "nombre")

@dataclass
class InventarioActual:
    id: Optional[int]
    producto_id: int
    lote_id: int
    cantidad_actual: float
    umbral_minimo: float
    actualizado_en: Optional[datetime] = None

    def __post_init__(self):
        self.cantidad_actual = CantidadInventario(float(self.cantidad_actual)).valor
        self.umbral_minimo = UmbralAlerta(float(self.umbral_minimo)).minimo

    @property
    def agotado(self) -> bool:
        return self.cantidad_actual <= 0

    @property
    def bajo_minimo(self) -> bool:
        return not self.agotado and UmbralAlerta(self.umbral_minimo).esta_por_debajo(self.cantidad_actual)

@dataclass
class MovimientoInventario:
    id: Optional[int]
    producto_id: int
    lote_id: int
    usuario_id: str
    tipo_movimiento: str
    motivo_movimiento: Optional[str]
    cantidad: float
    detalles: Optional[dict] = None
    creado_en: Optional[datetime] = None
    precio_unitario: Optional[float] = None
    valor_total: Optional[float] = None
    siembra_id: Optional[int] = None
    anulado_en: Optional[datetime] = None
    anulado_por: Optional[str] = None
    motivo_anulacion: Optional[str] = None
    fiado_id: Optional[int] = None

    def __post_init__(self):
        self.cantidad = CantidadMovimiento(float(self.cantidad)).valor
        self.tipo_movimiento = TipoMovimiento.desde_texto(self.tipo_movimiento).value
        if self.motivo_movimiento:
            self.motivo_movimiento = MotivoMovimiento.desde_texto(self.motivo_movimiento).value

        if self.precio_unitario is not None:
            self.precio_unitario = float(self.precio_unitario)
            if self.precio_unitario < 0:
                raise ValueError("El precio no puede ser negativo.")
            if not MotivoMovimiento.admite_precio(self.motivo_movimiento):
                raise ValueError("Solo las ventas, compras y devoluciones pueden tener precio.")

        if self.siembra_id is not None and not admite_siembra(self.tipo_movimiento, self.motivo_movimiento):
            raise ValueError("Solo las cosechas y las ventas se anotan a una siembra.")
        if self.fiado_id is not None and not (
            self.tipo_movimiento == "SALIDA" and self.motivo_movimiento == "VENTA"
        ):
            raise ValueError("Solo una venta puede quedar fiada.")

    @property
    def es_venta(self) -> bool:
        return self.tipo_movimiento == TipoMovimiento.SALIDA and self.motivo_movimiento == MotivoMovimiento.VENTA

    @property
    def anulado(self) -> bool:
        return self.anulado_en is not None

@dataclass
class InventarioDetalle:
    """Vista de lectura del inventario con datos del producto y del lote."""

    id: int
    producto_id: int
    producto_nombre: str
    producto_categoria: Optional[str]
    unidad_medida: Optional[str]
    producto_descripcion: Optional[str]
    lote_id: int
    lote_nombre: str
    ubicacion_descripcion: Optional[str]
    cantidad_actual: float
    umbral_minimo: float
    actualizado_en: Optional[datetime] = None
