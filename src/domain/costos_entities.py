import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import List, Optional

class _EnumTexto(str, Enum):
    @classmethod
    def desde_texto(cls, valor: str, campo: str):
        try:
            return cls(str(valor).strip().upper())
        except ValueError:
            validos = ", ".join(v.value for v in cls)
            raise ValueError(f"{campo} inválido: '{valor}'. Valores permitidos: {validos}.") from None

class CategoriaInsumo(_EnumTexto):
    FERTILIZANTE = "FERTILIZANTE"
    SEMILLA = "SEMILLA"
    AGROQUIMICO = "AGROQUIMICO"
    EMPAQUE = "EMPAQUE"
    HERRAMIENTA = "HERRAMIENTA"
    OTRO = "OTRO"

class CategoriaGasto(_EnumTexto):
    INSUMO = "INSUMO"
    MANO_DE_OBRA = "MANO_DE_OBRA"
    TRANSPORTE = "TRANSPORTE"
    EMPAQUE = "EMPAQUE"
    OTRO = "OTRO"
    CASA = "CASA"

class UnidadSiembra(_EnumTexto):
    PLANTA = "PLANTA"
    METRO_CUADRADO = "METRO_CUADRADO"
    SURCO = "SURCO"
    HECTAREA = "HECTAREA"

class MomentoAplicacion(_EnumTexto):
    SIEMBRA = "SIEMBRA"
    CRECIMIENTO = "CRECIMIENTO"
    COSECHA = "COSECHA"
    POSCOSECHA = "POSCOSECHA"

def _texto_obligatorio(valor: Optional[str], campo: str) -> str:
    limpio = (valor or "").strip()
    if not limpio:
        raise ValueError(f"El campo '{campo}' es obligatorio.")
    return limpio

def _unidad(valor: Optional[str]) -> Optional[str]:
    """Normaliza unidades: ' Kg ' → 'kg'. Así 'Kg' y 'kg' son la misma."""
    return valor.strip().lower() if valor and valor.strip() else None

@dataclass
class Insumo:
    id: Optional[int]
    usuario_id: str
    nombre: str
    unidad_medida: str
    categoria: str = CategoriaInsumo.OTRO.value
    contenido_por_unidad: Optional[float] = None
    unidad_contenido: Optional[str] = None
    ultimo_precio_unitario: Optional[float] = None
    descripcion: Optional[str] = None
    activo: bool = True
    creado_en: Optional[datetime] = None
    actualizado_en: Optional[datetime] = None

    def __post_init__(self):
        self.nombre = _texto_obligatorio(self.nombre, "nombre")
        self.unidad_medida = _unidad(_texto_obligatorio(self.unidad_medida, "unidad_medida"))
        self.categoria = CategoriaInsumo.desde_texto(self.categoria, "Categoría").value
        self.unidad_contenido = _unidad(self.unidad_contenido)

        if self.contenido_por_unidad is not None:
            self.contenido_por_unidad = float(self.contenido_por_unidad)
            if self.contenido_por_unidad <= 0:
                raise ValueError("El contenido por unidad debe ser mayor que cero.")
        if (self.contenido_por_unidad is None) != (self.unidad_contenido is None):
            raise ValueError(
                "Indica juntos cuánto trae cada presentación y en qué unidad (ej. 50 y 'kg')."
            )
        if self.ultimo_precio_unitario is not None:
            self.ultimo_precio_unitario = float(self.ultimo_precio_unitario)
            if self.ultimo_precio_unitario < 0:
                raise ValueError("El precio no puede ser negativo.")

    def acepta_unidad(self, unidad: str) -> bool:
        """La receta puede expresar cantidades en la unidad de compra o en la de aplicación."""
        return _unidad(unidad) in {self.unidad_medida, self.unidad_contenido}

    def presentaciones_necesarias(self, cantidad: float, unidad: str) -> float:
        """
        Cuántas presentaciones comprar para cubrir 'cantidad' en 'unidad'.
        Ej: 60 kg con bultos de 50 kg → 1.2 (el redondeo lo hace quien llama).
        """
        if _unidad(unidad) == self.unidad_contenido and self.contenido_por_unidad:
            return cantidad / self.contenido_por_unidad
        return cantidad

@dataclass
class Gasto:
    id: Optional[int]
    usuario_id: str
    categoria: str
    precio_unitario: float
    cantidad: float = 1
    lote_id: Optional[int] = None
    producto_id: Optional[int] = None
    insumo_id: Optional[int] = None
    concepto: Optional[str] = None
    fecha: Optional[date] = None
    valor_total: Optional[float] = None
    creado_en: Optional[datetime] = None
    siembra_id: Optional[int] = None
    anulado_en: Optional[datetime] = None
    anulado_por: Optional[str] = None
    motivo_anulacion: Optional[str] = None
    fiado_id: Optional[int] = None

    def __post_init__(self):
        self.categoria = CategoriaGasto.desde_texto(self.categoria, "Categoría").value
        self.cantidad = float(self.cantidad)
        self.precio_unitario = float(self.precio_unitario)
        self.concepto = (self.concepto or "").strip() or None

        if self.cantidad <= 0:
            raise ValueError("La cantidad del gasto debe ser mayor que cero.")
        if self.precio_unitario < 0:
            raise ValueError("El precio no puede ser negativo.")
        if self.insumo_id is not None and self.categoria != CategoriaGasto.INSUMO:
            raise ValueError("Solo los gastos de categoría INSUMO pueden tener un insumo asociado.")
        if self.insumo_id is None and not self.concepto:
            raise ValueError("Indica el insumo o describe en qué fue el gasto.")
        if self.categoria == CategoriaGasto.CASA and any(
            v is not None for v in (self.siembra_id, self.lote_id, self.producto_id)
        ):
            raise ValueError(
                "Los gastos de la casa no se anotan a una siembra ni a un lote: "
                "así no se suman al costo de tu cosecha."
            )

    @property
    def anulado(self) -> bool:
        return self.anulado_en is not None

    @property
    def es_de_la_casa(self) -> bool:
        return self.categoria == CategoriaGasto.CASA

@dataclass
class InsumoReceta:
    """Una línea de la receta: cuánto de un insumo necesita cada unidad sembrada."""

    insumo_id: int
    cantidad_por_unidad: float
    unidad: str
    momento_aplicacion: str = MomentoAplicacion.SIEMBRA.value
    notas: Optional[str] = None
    id: Optional[int] = None
    receta_id: Optional[int] = None
    insumo: Optional[Insumo] = None

    def __post_init__(self):
        self.cantidad_por_unidad = float(self.cantidad_por_unidad)
        if self.cantidad_por_unidad <= 0:
            raise ValueError("La cantidad por unidad sembrada debe ser mayor que cero.")
        self.unidad = _unidad(_texto_obligatorio(self.unidad, "unidad"))
        self.momento_aplicacion = MomentoAplicacion.desde_texto(
            self.momento_aplicacion, "Momento de aplicación"
        ).value

@dataclass
class RecetaCultivo:
    id: Optional[int]
    usuario_id: str
    producto_id: int
    unidad_siembra: str = UnidadSiembra.PLANTA.value
    rendimiento_por_unidad: Optional[float] = None
    dias_hasta_cosecha: Optional[int] = None
    notas: Optional[str] = None
    insumos: List[InsumoReceta] = field(default_factory=list)
    creado_en: Optional[datetime] = None
    actualizado_en: Optional[datetime] = None

    def __post_init__(self):
        self.unidad_siembra = UnidadSiembra.desde_texto(self.unidad_siembra, "Unidad de siembra").value
        if self.rendimiento_por_unidad is not None:
            self.rendimiento_por_unidad = float(self.rendimiento_por_unidad)
            if self.rendimiento_por_unidad <= 0:
                raise ValueError("El rendimiento debe ser mayor que cero.")
        if self.dias_hasta_cosecha is not None:
            self.dias_hasta_cosecha = int(self.dias_hasta_cosecha)
            if self.dias_hasta_cosecha <= 0:
                raise ValueError("Los días hasta la cosecha deben ser mayores que cero.")

        claves = [(l.insumo_id, l.momento_aplicacion) for l in self.insumos]
        if len(claves) != len(set(claves)):
            raise ValueError("Hay insumos repetidos en el mismo momento de aplicación.")

@dataclass
class LineaCompra:
    insumo_id: int
    insumo: str
    necesito: float
    unidad: str
    comprar: int
    presentacion: str
    precio_unitario: Optional[float]
    costo: Optional[float]

@dataclass
class PlanSiembra:
    producto_id: int
    unidades_a_sembrar: float
    unidad_siembra: str
    compras: List[LineaCompra]
    costo_total: float
    costo_completo: bool
    produccion_estimada: Optional[float]
    dias_hasta_cosecha: Optional[int]
    fecha_cosecha_estimada: Optional[date]
    costo_por_unidad_producida: Optional[float]

def calcular_plan_siembra(receta: RecetaCultivo, unidades: float, hoy: Optional[date] = None) -> PlanSiembra:
    """
    Regla de negocio pura: con la receta y las unidades a sembrar calcula
    cuánto comprar de cada insumo, cuánto cuesta y cuánto se producirá.
    """
    if unidades <= 0:
        raise ValueError("La cantidad a sembrar debe ser mayor que cero.")

    acumulado: dict[tuple[int, str], float] = {}
    insumos: dict[int, Insumo] = {}
    for linea in receta.insumos:
        if linea.insumo is None:
            continue
        clave = (linea.insumo_id, linea.unidad)
        acumulado[clave] = acumulado.get(clave, 0.0) + linea.cantidad_por_unidad * unidades
        insumos[linea.insumo_id] = linea.insumo

    compras: List[LineaCompra] = []
    for (insumo_id, unidad), necesito in acumulado.items():
        insumo = insumos[insumo_id]
        comprar = math.ceil(round(insumo.presentaciones_necesarias(necesito, unidad), 6))
        precio = insumo.ultimo_precio_unitario
        compras.append(LineaCompra(
            insumo_id=insumo_id,
            insumo=insumo.nombre,
            necesito=round(necesito, 3),
            unidad=unidad,
            comprar=comprar,
            presentacion=insumo.unidad_medida,
            precio_unitario=precio,
            costo=round(comprar * precio, 2) if precio is not None else None,
        ))

    compras.sort(key=lambda c: c.insumo)
    costo_total = round(sum(c.costo or 0 for c in compras), 2)
    produccion = (
        round(receta.rendimiento_por_unidad * unidades, 2) if receta.rendimiento_por_unidad else None
    )
    hoy = hoy or date.today()

    return PlanSiembra(
        producto_id=receta.producto_id,
        unidades_a_sembrar=unidades,
        unidad_siembra=receta.unidad_siembra,
        compras=compras,
        costo_total=costo_total,
        costo_completo=all(c.costo is not None for c in compras),
        produccion_estimada=produccion,
        dias_hasta_cosecha=receta.dias_hasta_cosecha,
        fecha_cosecha_estimada=(
            hoy + timedelta(days=receta.dias_hasta_cosecha) if receta.dias_hasta_cosecha else None
        ),
        costo_por_unidad_producida=(
            round(costo_total / produccion, 2) if produccion and costo_total else None
        ),
    )
