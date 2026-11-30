from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Iterable, Optional

MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

LARGO_MAXIMO_TERRENO = 100
MOVIMIENTOS_CON_SIEMBRA = {("ENTRADA", "COSECHA"), ("SALIDA", "VENTA")}

def _valor(v) -> str:
    """Acepta el texto o el miembro del Enum."""
    return str(getattr(v, "value", v) or "")

def admite_siembra(tipo_movimiento, motivo_movimiento) -> bool:
    return (_valor(tipo_movimiento), _valor(motivo_movimiento)) in MOVIMIENTOS_CON_SIEMBRA

class EstadoSiembra(str, Enum):
    ACTIVA = "ACTIVA"
    CERRADA = "CERRADA"

    @classmethod
    def desde_texto(cls, valor) -> "EstadoSiembra":
        try:
            return cls(_valor(valor).strip().upper())
        except ValueError:
            raise ValueError(f"Estado de siembra inválido: '{valor}'. Usa ACTIVA o CERRADA.") from None

class SiembraCerrada(ValueError):
    """Se intentó anotar algo que una siembra cerrada ya no acepta."""

class SiembraConRegistros(Exception):
    """No se puede borrar una siembra que ya tiene gastos, cosechas o ventas."""

def _fecha(valor, campo: str) -> Optional[date]:
    if valor is None or isinstance(valor, date) and not isinstance(valor, datetime):
        return valor
    if isinstance(valor, datetime):
        return valor.date()
    try:
        return date.fromisoformat(str(valor).strip()[:10])
    except ValueError:
        raise ValueError(f"La {campo} no es válida; usa el formato AAAA-MM-DD.") from None

def nombre_de_siembra(producto_nombre: Optional[str], terreno: Optional[str], fecha_siembra) -> str:
    """'Papa en La Esperanza, marzo 2026' (o 'Papa, marzo 2026' sin terreno)."""
    fecha = _fecha(fecha_siembra, "fecha de siembra")
    cuando = f"{MESES[fecha.month - 1]} {fecha.year}"
    producto = (producto_nombre or "Siembra").strip()
    producto = producto[:1].upper() + producto[1:]
    return f"{producto} en {terreno}, {cuando}" if terreno else f"{producto}, {cuando}"

def _fecha_legible(d: date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"

@dataclass
class Siembra:
    id: Optional[int]
    usuario_id: str
    producto_id: int
    fecha_siembra: date
    terreno: Optional[str] = None
    fecha_cierre: Optional[date] = None
    estado: str = EstadoSiembra.ACTIVA.value
    notas: Optional[str] = None
    creado_en: Optional[datetime] = None
    actualizado_en: Optional[datetime] = None
    producto_nombre: Optional[str] = None
    producto_unidad: Optional[str] = None

    def __post_init__(self):
        self.fecha_siembra = _fecha(self.fecha_siembra, "fecha de siembra")
        if self.fecha_siembra is None:
            raise ValueError("Indica cuándo sembraste.")
        self.fecha_cierre = _fecha(self.fecha_cierre, "fecha de cierre")
        self.estado = EstadoSiembra.desde_texto(self.estado).value
        self.notas = (self.notas or "").strip() or None
        self.terreno = " ".join((self.terreno or "").split()) or None
        if self.terreno and len(self.terreno) > LARGO_MAXIMO_TERRENO:
            raise ValueError(f"El nombre del terreno no puede pasar de {LARGO_MAXIMO_TERRENO} letras.")

        if self.fecha_cierre and self.fecha_cierre < self.fecha_siembra:
            raise ValueError("La siembra no se puede cerrar antes de la fecha en que se sembró.")
        if (self.estado == EstadoSiembra.CERRADA) != (self.fecha_cierre is not None):
            raise ValueError("Una siembra cerrada necesita su fecha de cierre, y una activa no la lleva.")

    @property
    def activa(self) -> bool:
        return self.estado == EstadoSiembra.ACTIVA

    @property
    def nombre(self) -> str:
        """Como la nombra el campesino: 'Papa en La Esperanza, marzo 2026'."""
        return nombre_de_siembra(self.producto_nombre, self.terreno, self.fecha_siembra)

    def cerrar(self, fecha: Optional[date] = None, hoy: Optional[date] = None) -> None:
        hoy = hoy or date.today()
        fecha = _fecha(fecha, "fecha de cierre") or hoy
        if not self.activa:
            raise ValueError("Esta siembra ya está cerrada.")
        if fecha > hoy:
            raise ValueError("La fecha de cierre no puede ser futura.")
        if fecha < self.fecha_siembra:
            raise ValueError("La siembra no se puede cerrar antes de la fecha en que se sembró.")
        self.estado, self.fecha_cierre = EstadoSiembra.CERRADA.value, fecha

    def reabrir(self) -> None:
        if self.activa:
            raise ValueError("Esta siembra ya está activa.")
        self.estado, self.fecha_cierre = EstadoSiembra.ACTIVA.value, None

    def validar_gasto(self, fecha_gasto: Optional[date]) -> None:
        """
        Se aceptan gastos anteriores a la siembra (la semilla y el abono se compran antes)
        y gastos que se anotan tarde, siempre que hayan ocurrido antes del cierre.
        """
        fecha_gasto = _fecha(fecha_gasto, "fecha del gasto") or date.today()
        if self.fecha_cierre and fecha_gasto > self.fecha_cierre:
            raise SiembraCerrada(
                f"La siembra {self.nombre} se cerró el {_fecha_legible(self.fecha_cierre)} y este gasto "
                "es posterior. Anótalo como gasto general de la finca, o reabre la siembra."
            )

    def validar_cosecha(self) -> None:
        if not self.activa:
            raise SiembraCerrada(
                f"La siembra {self.nombre} está cerrada y ya no recibe cosechas. "
                "Si todavía estás cosechando, reábrela."
            )

    def es_de(self, producto_id: int) -> bool:
        return self.producto_id == producto_id

@dataclass
class ResumenSiembra:
    """Los totales de una siembra, calculados desde sus registros vigentes."""

    total_gastado: float
    total_vendido: float
    ventas_sin_precio: int
    cantidad_cosechada: float
    cantidad_vendida: float
    numero_gastos: int
    numero_cosechas: int
    numero_ventas: int

def _vigente(registro: dict) -> bool:
    return not (registro.get("anulado") or registro.get("anulado_en"))

def resumir_siembra(gastos: Iterable[dict], movimientos: Iterable[dict]) -> ResumenSiembra:
    gastos = [g for g in gastos if _vigente(g)]
    movimientos = [m for m in movimientos if _vigente(m)]
    cosechas = [m for m in movimientos if m.get("motivo_movimiento") == "COSECHA"]
    ventas = [m for m in movimientos if m.get("motivo_movimiento") == "VENTA"]

    return ResumenSiembra(
        total_gastado=round(sum(float(g.get("valor_total") or 0) for g in gastos), 2),
        total_vendido=round(sum(float(v.get("valor_total") or 0) for v in ventas), 2),
        ventas_sin_precio=sum(1 for v in ventas if v.get("valor_total") is None),
        cantidad_cosechada=round(sum(float(c.get("cantidad") or 0) for c in cosechas), 3),
        cantidad_vendida=round(sum(float(v.get("cantidad") or 0) for v in ventas), 3),
        numero_gastos=len(gastos),
        numero_cosechas=len(cosechas),
        numero_ventas=len(ventas),
    )

UNIDADES_DE_PESO = {"kg", "kilo", "kilos", "kilogramo", "kilogramos"}
DIAS_VIGENCIA_PRECIO = 7

def como_va(
    resumen: ResumenSiembra,
    unidad: Optional[str],
    stock: Optional[float],
    peso_kg: Optional[float],
    precio: Optional[dict],
    hoy: Optional[date] = None,
) -> dict:
    """
    Las cifras de la pantalla "¿Cómo va mi siembra?". Lo real y lo estimado van separados:
    - resultado = lo vendido − lo gastado (solo lo que ya pasó);
    - costo por unidad = lo gastado ÷ lo cosechado (el precio mínimo para no perder);
    - por vender = lo cosechado − lo vendido, sin pasarse de lo que hay en el inventario
      (una parte se pudo dañar o consumir en la casa);
    - si vendiera hoy = lo que queda por vender × el precio de la central. Es un ESTIMADO:
      nunca se suma al resultado, y solo se da con un precio de 7 días o menos.
    precio: {precio_kg, semana (inicio), lugar} o None.
    """
    hoy = hoy or date.today()
    gastado, vendido = resumen.total_gastado, resumen.total_vendido
    cosechado, vendido_cant = resumen.cantidad_cosechada, resumen.cantidad_vendida
    es_kg = (unidad or "").strip().lower() in UNIDADES_DE_PESO

    por_vender = max(0.0, cosechado - vendido_cant)
    if stock is not None:
        por_vender = min(por_vender, max(0.0, stock))

    estimado, sin_estimado = None, None
    if por_vender <= 0:
        sin_estimado = "No te queda nada por vender de esta siembra."
    elif not precio or not precio.get("precio_kg"):
        sin_estimado = "No encontramos el precio de tu central para este producto."
    else:
        fin_semana = _fecha(precio["semana"], "semana del precio") + timedelta(days=6)
        if (hoy - fin_semana).days > DIAS_VIGENCIA_PRECIO:
            sin_estimado = "El último precio de tu central tiene más de una semana; esperamos el boletín nuevo."
        else:
            kilos = por_vender if es_kg else (por_vender * peso_kg if peso_kg else None)
            if kilos is None:
                sin_estimado = ("Para estimar cuánto te darían, dinos en Productos cuánto pesa cada "
                                f"{unidad or 'unidad'}: la central paga por kilo.")
            else:
                estimado = {
                    "valor": round(kilos * float(precio["precio_kg"])),
                    "precio_kg": float(precio["precio_kg"]),
                    "kilos": round(kilos, 2),
                    "semana": str(precio["semana"]),
                    "lugar": precio.get("lugar"),
                }

    return {
        "resultado": round(vendido - gastado, 2),
        "margen_pct": round((vendido - gastado) / vendido * 100, 1) if vendido > 0 else None,
        "costo_por_unidad": round(gastado / cosechado, 2) if gastado > 0 and cosechado > 0 else None,
        "unidad": unidad,
        "por_vender": round(por_vender, 3),
        "si_vendiera_hoy": estimado,
        "sin_estimado": sin_estimado,
    }
