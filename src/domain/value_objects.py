from dataclasses import dataclass
from enum import Enum
from typing import Optional

@dataclass(frozen=True)
class CantidadInventario:
    """Cantidad física en el inventario agrícola (nunca negativa)."""

    valor: float

    def __post_init__(self):
        if self.valor < 0:
            raise ValueError("La cantidad en el inventario no puede ser un número negativo.")

    def __add__(self, otro: "CantidadInventario") -> "CantidadInventario":
        return CantidadInventario(self.valor + otro.valor)

    def __sub__(self, otro: "CantidadInventario") -> "CantidadInventario":
        resultado = self.valor - otro.valor
        if resultado < 0:
            raise ValueError("La operación genera un stock negativo no permitido.")
        return CantidadInventario(resultado)

@dataclass(frozen=True)
class CantidadMovimiento:
    """Cantidad que entra o sale en un movimiento (siempre mayor que cero)."""

    valor: float

    def __post_init__(self):
        if self.valor <= 0:
            raise ValueError("La cantidad del movimiento debe ser mayor que cero.")

@dataclass(frozen=True)
class UmbralAlerta:
    """Límite mínimo antes de disparar una alerta de reposición."""

    minimo: float

    def __post_init__(self):
        if self.minimo < 0:
            raise ValueError("El umbral de alerta mínimo no puede ser negativo.")

    def esta_por_debajo(self, stock_actual: float) -> bool:
        """Verifica si el inventario actual rompe el umbral mínimo."""
        return stock_actual < self.minimo

class TipoMovimiento(str, Enum):
    ENTRADA = "ENTRADA"
    SALIDA = "SALIDA"
    AJUSTE = "AJUSTE"

    @classmethod
    def desde_texto(cls, valor: str) -> "TipoMovimiento":
        try:
            return cls(str(valor).strip().upper())
        except ValueError:
            validos = ", ".join(t.value for t in cls)
            raise ValueError(f"Tipo de movimiento inválido: '{valor}'. Debe ser {validos}.") from None

class MotivoMovimiento(str, Enum):
    """Debe coincidir con el CHECK de motivo_movimiento en la base de datos."""

    COMPRA = "COMPRA"
    COSECHA = "COSECHA"
    DEVOLUCION = "DEVOLUCION"
    VENTA = "VENTA"
    CONSUMO_PROPIO = "CONSUMO_PROPIO"
    MERMA = "MERMA"
    VENCIMIENTO = "VENCIMIENTO"
    ROBO_PERDIDA = "ROBO_PERDIDA"
    TRASLADO_SALIDA = "TRASLADO_SALIDA"
    TRASLADO_ENTRADA = "TRASLADO_ENTRADA"
    AJUSTE_CONTEO_IA = "AJUSTE_CONTEO_IA"
    AJUSTE_MANUAL = "AJUSTE_MANUAL"
    AJUSTE_INVENTARIO = "AJUSTE_INVENTARIO"
    OTRO = "OTRO"

    @classmethod
    def desde_texto(cls, valor: str) -> "MotivoMovimiento":
        try:
            return cls(str(valor).strip().upper())
        except ValueError:
            raise ValueError(f"Motivo de movimiento inválido: '{valor}'.") from None

    @staticmethod
    def admite_precio(motivo: Optional[str]) -> bool:
        """Solo las ventas, compras y devoluciones tienen precio."""
        return motivo in {"VENTA", "COMPRA", "DEVOLUCION"}

    @property
    def es_perdida(self) -> bool:
        return self in {MotivoMovimiento.MERMA, MotivoMovimiento.VENCIMIENTO, MotivoMovimiento.ROBO_PERDIDA}
