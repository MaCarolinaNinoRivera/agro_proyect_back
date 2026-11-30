import math
from dataclasses import dataclass, field
from typing import List, Optional

PRIORIDAD_ORDEN = {"ALTA": 0, "MEDIA": 1, "BAJA": 2}
UMBRAL_CAMBIO_MEDIO = 3.0
UMBRAL_CAMBIO_ALTO = 10.0

DIAS_STOCK_CRITICO = 5
DIAS_STOCK_LENTO = 21
PORCENTAJE_PERDIDAS_ALTO = 30
DIAS_PLAN_SIEMBRA = 30

def numero(valor: float) -> str:
    """2.0 → '2' · 2.5 → '2,5' · 1500 → '1.500'"""
    if valor is None:
        return "0"
    if float(valor).is_integer():
        return f"{int(valor):,}".replace(",", ".")
    return f"{valor:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")

def pesos(valor: float) -> str:
    """3250 → '$3.250'"""
    return "$" + f"{round(valor):,}".replace(",", ".")

def cantidad_con_unidad(valor: float, unidad: Optional[str]) -> str:
    """(1, 'unidad') → '1 unidad' · (4, 'unidad') → '4 unidades' · (2, 'kg') → '2 kg'"""
    unidad = (unidad or "unidad").strip().lower()
    if unidad in {"kg", "g", "l"} or valor == 1:
        return f"{numero(valor)} {unidad}"
    plural = unidad + ("es" if unidad.endswith(("d", "l", "n", "r")) else "s")
    return f"{numero(valor)} {plural}"

def enumerar(items: List[str]) -> str:
    """['a', 'b', 'c'] → 'a, b y c'"""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " y " + items[-1]

def verbo(singular: str, plural: str, valor: float) -> str:
    return singular if valor == 1 else plural

@dataclass
class SemaforoPrecio:
    color: str
    direccion: str
    intensidad: str
    variacion: Optional[float]
    mensaje: str

def clasificar_precio(variacion: Optional[float]) -> SemaforoPrecio:
    """
    Visto desde quien VENDE: que el precio suba es bueno (verde),
    que baje es malo (naranja o rojo según cuánto).
    """
    if variacion is None:
        return SemaforoPrecio("GRIS", "SIN_DATO", "SIN_DATO", None, "Sin precio de referencia")

    cambio = abs(variacion)
    if cambio < UMBRAL_CAMBIO_MEDIO:
        return SemaforoPrecio("AMARILLO", "ESTABLE", "POCO", variacion, "Precio estable")

    intensidad = "ALTO" if cambio >= UMBRAL_CAMBIO_ALTO else "MEDIO"
    if variacion > 0:
        texto = "Subió mucho" if intensidad == "ALTO" else "Está subiendo"
        return SemaforoPrecio("VERDE", "SUBE", intensidad, variacion, texto)

    color = "ROJO" if intensidad == "ALTO" else "NARANJA"
    texto = "Bajó mucho" if intensidad == "ALTO" else "Está bajando"
    return SemaforoPrecio(color, "BAJA", intensidad, variacion, texto)

@dataclass
class LineaCompraResumen:
    insumo: str
    comprar: int
    presentacion: str
    costo: Optional[float]

@dataclass
class PlanSiembraResumen:
    unidades: float
    unidad_siembra: str
    compras: List[LineaCompraResumen]
    costo_total: float
    produccion_estimada: Optional[float]
    dias_hasta_cosecha: Optional[int]

@dataclass
class DatosProducto:
    nombre: str
    unidad: Optional[str]
    stock: float
    dias_ventana: int
    ventas: float
    entradas: float
    perdidas: float
    salidas_sin_clasificar: float
    demanda_diaria: float
    dias_agotamiento: Optional[float]
    ventas_con_precio: int = 0
    precio_venta_promedio: Optional[float] = None
    peso_kg: Optional[float] = None
    precio_central_kg: Optional[float] = None 
    mercado: Optional[str] = None
    semaforo: Optional[SemaforoPrecio] = None
    costo_por_unidad: Optional[float] = None
    tiene_receta: bool = False
    plan_siembra: Optional[PlanSiembraResumen] = None

@dataclass
class Consejo:
    tipo: str
    prioridad: str
    titulo: str
    mensaje: str
    accion: str

    @property
    def texto(self) -> str:
        return f"{self.mensaje} {self.accion}"

@dataclass
class ResultadoConsejos:
    resumen: str
    consejos: List[Consejo] = field(default_factory=list)

    @property
    def principal(self) -> Optional[Consejo]:
        return self.consejos[0] if self.consejos else None

def _texto_plan(plan: PlanSiembraResumen, nombre: str, unidad: Optional[str]) -> str:
    compras = enumerar([
        f"{cantidad_con_unidad(c.comprar, c.presentacion)} de {c.insumo.lower()}"
        for c in plan.compras[:4]
    ])
    texto = f"Para sembrar {numero(plan.unidades)} {plan.unidad_siembra.lower()}s compra {compras}"
    if plan.costo_total:
        texto += f": unos {pesos(plan.costo_total)}"
    texto += "."
    if plan.produccion_estimada and plan.dias_hasta_cosecha:
        meses = max(1, round(plan.dias_hasta_cosecha / 30))
        texto += (
            f" En unos {meses} {'mes' if meses == 1 else 'meses'} tendrías cerca de "
            f"{cantidad_con_unidad(plan.produccion_estimada, unidad)} de {nombre}."
        )
    return texto

def generar_consejos(d: DatosProducto, maximo: int = 3) -> ResultadoConsejos:
    nombre = d.nombre.lower()
    consejos: List[Consejo] = []
    hay_stock = d.stock > 0

    if not hay_stock and (d.ventas > 0 or d.entradas > 0):
        accion = (
            _texto_plan(d.plan_siembra, nombre, d.unidad)
            if d.plan_siembra
            else "Planea la próxima cosecha. Si agregas la receta del cultivo en Productos, te diremos qué comprar y cuánto cuesta."
        )
        consejos.append(Consejo(
            "REABASTECER", "ALTA", f"Ya no tienes {nombre}",
            f"Se te acabó: no te queda {nombre}.", accion,
        ))
    elif d.dias_agotamiento is not None and d.dias_agotamiento <= DIAS_STOCK_CRITICO:
        dias = max(1, round(d.dias_agotamiento))
        accion = (
            _texto_plan(d.plan_siembra, nombre, d.unidad)
            if d.plan_siembra
            else "Prepara la próxima cosecha para no quedarte sin producto."
        )
        consejos.append(Consejo(
            "RIESGO_AGOTAMIENTO", "ALTA", f"Pronto te quedarás sin {nombre}",
            f"Al ritmo que vendes, tu {nombre} alcanza para {dias} {'día' if dias == 1 else 'días'}.", accion,
        ))

    if d.costo_por_unidad and d.precio_venta_promedio is not None:
        if d.precio_venta_promedio < d.costo_por_unidad:
            perdida = d.costo_por_unidad - d.precio_venta_promedio
            consejos.append(Consejo(
                "VENTA_SIN_GANANCIA", "ALTA", f"Estás perdiendo plata con tu {nombre}",
                f"Vendes a {pesos(d.precio_venta_promedio)} pero producir cada {d.unidad or 'unidad'} te cuesta {pesos(d.costo_por_unidad)}: pierdes {pesos(perdida)} en cada una.",
                "Sube tu precio o busca bajar costos (insumos o transporte).",
            ))

    total_salidas = d.ventas + d.perdidas
    if d.perdidas > 0 and total_salidas > 0:
        porcentaje = d.perdidas / total_salidas * 100
        if porcentaje >= PORCENTAJE_PERDIDAS_ALTO:
            de_cada_10 = max(1, round(porcentaje / 10))
            consejos.append(Consejo(
                "PERDIDAS_ALTAS", "ALTA" if porcentaje >= 50 else "MEDIA",
                f"Se está dañando parte de tu {nombre}",
                f"De cada 10 que salieron, {de_cada_10} se {verbo('perdió', 'perdieron', de_cada_10)} ({cantidad_con_unidad(d.perdidas, d.unidad)}).",
                "Vende más seguido y en menos cantidad, o cosecha solo lo que vas a vender esa semana.",
            ))

    s = d.semaforo
    if s and s.direccion in {"SUBE", "BAJA"} and hay_stock:
        cambio = f"{numero(abs(s.variacion))}%"
        lugar = f"en la central de {d.mercado.title()}" if d.mercado else "en las centrales de abasto"
        if s.direccion == "SUBE":
            consejos.append(Consejo(
                "BUEN_MOMENTO_VENDER", "ALTA" if s.intensidad == "ALTO" else "MEDIA",
                f"Buen momento para vender {nombre}",
                f"El precio {lugar} subió {cambio} esta semana.",
                f"Tienes {cantidad_con_unidad(d.stock, d.unidad)}: es un buen momento para vender.",
            ))
        else:
            consejos.append(Consejo(
                "PRECIO_BAJANDO", "MEDIA" if s.intensidad == "ALTO" else "BAJA",
                f"Está bajando el precio de {nombre}",
                f"El precio {lugar} bajó {cambio} esta semana.",
                "Si tu producto se daña rápido, véndelo pronto. Si aguanta, espera unos días.",
            ))

    if d.precio_venta_promedio and d.precio_central_kg and d.peso_kg:
        tu_precio_kg = d.precio_venta_promedio / d.peso_kg
        if tu_precio_kg < d.precio_central_kg * 0.5:
            consejos.append(Consejo(
                "PRECIO_BAJO", "MEDIA", f"Puede que estés vendiendo barato tu {nombre}",
                f"Te pagan unos {pesos(tu_precio_kg)} el kilo y en la central está a {pesos(d.precio_central_kg)}.",
                "El intermediario siempre paga menos, pero la diferencia es grande: compara con otros compradores.",
            ))

    if hay_stock and d.dias_agotamiento is not None and d.dias_agotamiento > DIAS_STOCK_LENTO:
        semanas = round(d.dias_agotamiento / 7)
        consejos.append(Consejo(
            "VENTA_LENTA", "MEDIA", f"Tu {nombre} se está vendiendo lento",
            f"Al ritmo actual, lo que tienes te dura unas {semanas} semanas, y se puede dañar antes.",
            "Ofrécelo a más compradores o vende por cantidad con un pequeño descuento.",
        ))

    if d.salidas_sin_clasificar > 0:
        consejos.append(Consejo(
            "CLASIFICAR_SALIDAS", "MEDIA", f"Cuéntanos qué pasó con tu {nombre}",
            f"Según las fotos, {verbo('salió', 'salieron', d.salidas_sin_clasificar)} {cantidad_con_unidad(d.salidas_sin_clasificar, d.unidad)} sin saber por qué.",
            "En Movimientos, marca si fueron ventas (con su precio) o pérdidas. Así los consejos serán más precisos.",
        ))

    if d.ventas > 0 and d.ventas_con_precio == 0:
        consejos.append(Consejo(
            "REGISTRAR_PRECIOS", "BAJA", "Anota a cuánto vendes",
            f"Registraste ventas de {nombre}, pero sin precio.",
            "Cuando registres una venta, escribe el precio: así sabrás si estás ganando.",
        ))
    elif hay_stock and d.ventas == 0 and not consejos:
        consejos.append(Consejo(
            "SIN_VENTAS", "BAJA", f"Aún no hay ventas de {nombre}",
            f"Tienes {cantidad_con_unidad(d.stock, d.unidad)} y no registraste ventas en los últimos {d.dias_ventana} días.",
            "Cuando vendas, regístralo con su precio para saber cuánto te dura y cuánto ganas.",
        ))

    consejos.sort(key=lambda c: PRIORIDAD_ORDEN[c.prioridad])
    return ResultadoConsejos(resumen=_resumen(d), consejos=consejos[:maximo])

def _resumen(d: DatosProducto) -> str:
    """Una o dos frases con lo que pasó en el periodo, sin tecnicismos."""
    nombre = d.nombre.lower()
    partes = []
    if d.entradas:
        partes.append(f"{verbo('entró', 'entraron', d.entradas)} {cantidad_con_unidad(d.entradas, d.unidad)}")
    if d.ventas:
        partes.append(f"vendiste {cantidad_con_unidad(d.ventas, d.unidad)}")
    if d.perdidas:
        partes.append(f"se {verbo('perdió', 'perdieron', d.perdidas)} {cantidad_con_unidad(d.perdidas, d.unidad)}")

    if partes:
        texto = f"En los últimos {d.dias_ventana} días {enumerar(partes)}."
    else:
        texto = f"En los últimos {d.dias_ventana} días no hubo movimientos de {nombre}."
    texto += f" Hoy tienes {cantidad_con_unidad(d.stock, d.unidad)}."

    if d.precio_venta_promedio:
        texto += f" Lo vendiste en promedio a {pesos(d.precio_venta_promedio)} por {d.unidad or 'unidad'}."
    if d.costo_por_unidad:
        texto += f" Producir cada {d.unidad or 'unidad'} te cuesta unos {pesos(d.costo_por_unidad)}."
    if d.precio_central_kg:
        lugar = f"la central de {d.mercado.title()}" if d.mercado else "las centrales de abasto"
        texto += f" En {lugar} el kilo está a {pesos(d.precio_central_kg)}"
        if d.semaforo and d.semaforo.variacion is not None and d.semaforo.direccion != "ESTABLE":
            cambio = "subió" if d.semaforo.direccion == "SUBE" else "bajó"
            texto += f" ({cambio} {numero(abs(d.semaforo.variacion))}% esta semana)"
        texto += "."
    return texto
