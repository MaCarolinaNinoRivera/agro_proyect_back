from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Optional

LARGO_MAXIMO_NOMBRE = 100

class SentidoFiado(str, Enum):
    ME_DEBEN = "ME_DEBEN"
    DEBO = "DEBO"

    @classmethod
    def desde_texto(cls, valor) -> "SentidoFiado":
        try:
            return cls(str(getattr(valor, "value", valor)).strip().upper())
        except ValueError:
            raise ValueError(f"Sentido inválido: '{valor}'. Usa ME_DEBEN o DEBO.") from None

class EstadoFiado(str, Enum):
    PAGADO = "PAGADO"
    VENCIDO = "VENCIDO"
    PENDIENTE = "PENDIENTE"

class FiadoConPagos(ValueError):
    """Se intentó dejar una deuda por debajo de lo que ya se pagó o abonó."""

def pesos(valor: float) -> str:
    """85000 → '$85.000' (como se escribe en Colombia)."""
    return "$" + f"{round(valor):,}".replace(",", ".")

def nombre_persona(valor: Optional[str]) -> str:
    limpio = " ".join((valor or "").split())
    if not limpio:
        raise ValueError("Escribe el nombre de quien debe o a quien le debes.")
    if len(limpio) > LARGO_MAXIMO_NOMBRE:
        raise ValueError(f"El nombre no puede pasar de {LARGO_MAXIMO_NOMBRE} letras.")
    return limpio

def _fecha(valor) -> Optional[date]:
    if valor is None or (isinstance(valor, date) and not isinstance(valor, datetime)):
        return valor
    if isinstance(valor, datetime):
        return valor.date()
    try:
        return date.fromisoformat(str(valor).strip()[:10])
    except ValueError:
        raise ValueError("La fecha no es válida; usa el formato AAAA-MM-DD.") from None

@dataclass
class Persona:
    id: Optional[int]
    usuario_id: str
    nombre: str
    telefono: Optional[str] = None

    def __post_init__(self):
        self.nombre = nombre_persona(self.nombre)
        self.telefono = (self.telefono or "").strip() or None

@dataclass
class FiadoNuevo:
    """Lo que se sabe al vender o gastar fiado. El total es el de la venta o los gastos."""

    usuario_id: str
    sentido: str
    persona_nombre: str
    total: float
    pagado_ahora: float = 0
    fecha: Optional[date] = None
    fecha_limite: Optional[date] = None
    nota: Optional[str] = None

    def __post_init__(self):
        self.sentido = SentidoFiado.desde_texto(self.sentido).value
        self.persona_nombre = nombre_persona(self.persona_nombre)
        self.total = round(float(self.total or 0), 2)
        self.pagado_ahora = round(float(self.pagado_ahora or 0), 2)
        self.fecha = _fecha(self.fecha) or date.today()
        self.fecha_limite = _fecha(self.fecha_limite)
        self.nota = (self.nota or "").strip()[:200] or None

        venta = self.sentido == SentidoFiado.ME_DEBEN
        if self.total <= 0:
            raise ValueError(
                "Para fiar, la venta necesita precio: así sabemos cuánto te deben."
                if venta else "Para quedar debiendo, el gasto necesita su valor."
            )
        if self.pagado_ahora < 0:
            raise ValueError("Lo pagado no puede ser negativo.")
        if self.pagado_ahora >= self.total:
            raise ValueError(
                f"Si {'te pagaron' if venta else 'pagaste'} {pesos(self.pagado_ahora)} de "
                f"{pesos(self.total)}, no quedó debiendo nada: marca "
                f"{'«me pagó todo»' if venta else '«lo pagué»'}."
            )
        if self.fecha_limite and self.fecha_limite < self.fecha:
            raise ValueError("La fecha para pagar no puede ser antes de la venta o el gasto.")

    @property
    def saldo(self) -> float:
        return round(self.total - self.pagado_ahora, 2)

@dataclass
class SaldoFiado:
    """Un fiado con su saldo calculado (de la vista fiados_con_saldo)."""

    id: int
    sentido: str
    persona_id: int
    persona_nombre: str
    total: float
    pagado_al_registrar: float
    abonado: float
    fecha: date
    fecha_limite: Optional[date] = None
    nota: Optional[str] = None
    anulado: bool = False

    @property
    def pagado(self) -> float:
        return round(self.pagado_al_registrar + self.abonado, 2)

    @property
    def saldo(self) -> float:
        return round(self.total - self.pagado, 2)

    def estado(self, hoy: Optional[date] = None) -> str:
        if self.saldo <= 0:
            return EstadoFiado.PAGADO.value
        if self.fecha_limite and self.fecha_limite < (hoy or date.today()):
            return EstadoFiado.VENCIDO.value
        return EstadoFiado.PENDIENTE.value

    def dias_sin_pagar(self, hoy: Optional[date] = None) -> int:
        return ((hoy or date.today()) - self.fecha).days

def validar_abono(valor: float, saldo: float) -> float:
    valor = round(float(valor), 2)
    if valor <= 0:
        raise ValueError("El abono debe ser mayor que cero.")
    if saldo <= 0:
        raise ValueError("Esta deuda ya está saldada.")
    if valor > saldo:
        raise ValueError(f"El abono ({pesos(valor)}) es mayor que lo que falta ({pesos(saldo)}).")
    return valor

def validar_nuevo_total(nuevo_total: float, pagado: float) -> None:
    """Al corregir el precio de una venta fiada (o un gasto), no puede quedar debajo de lo ya pagado."""
    if round(nuevo_total, 2) < round(pagado, 2):
        raise FiadoConPagos(
            f"Ya se pagaron {pesos(pagado)} de esta deuda; el total no puede quedar en "
            f"{pesos(nuevo_total)}. Anula primero los abonos que sobren."
        )

@dataclass
class FlujoMes:
    """
    Lo que entró y salió en el periodo: la plata que se movió de verdad.
    Una venta fiada entra cuando la pagan; no es ganancia, es plata en la mano.
    """

    entro: float
    salio: float
    salio_casa: float
    ventas_sin_precio: int = 0

    @property
    def neto(self) -> float:
        return round(self.entro - self.salio, 2)
