import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Set

from src.domain.cuentas_entities import pesos

DIAS_VIGENCIA = 7
DIAS_FIADO = 30
DIAS_ANTES_DE_VENCER = 3
DIAS_AGOTARSE = 7
PCT_PRECIO_ALTO = 15
SEMANAS_COSTUMBRE = 26
PCT_PRONOSTICO = 8
TOPE_NUEVAS = 5

class TipoAlerta(str, Enum):
    FIADO_SIN_PAGAR = "FIADO_SIN_PAGAR"
    DEUDA_VENCE = "DEUDA_VENCE"
    PRECIO_OBJETIVO = "PRECIO_OBJETIVO"
    PRECIO_ALTO = "PRECIO_ALTO"
    PRONOSTICO_CAMBIO = "PRONOSTICO_CAMBIO"
    INVENTARIO_BAJO = "INVENTARIO_BAJO"

@dataclass
class Alerta:
    tipo: str
    clave: str
    titulo: str
    mensaje: str
    fecha_dato: date
    prioridad: int = 2
    accion: Optional[str] = None
    ruta: Optional[str] = None
    datos: Dict[str, Any] = field(default_factory=dict)

def _fecha(valor) -> Optional[date]:
    if valor is None or (isinstance(valor, date) and not isinstance(valor, datetime)):
        return valor
    if isinstance(valor, datetime):
        return valor.date()
    return date.fromisoformat(str(valor)[:10])

def vigente(fecha_dato, hoy: date) -> bool:
    """El dato que dispara la alerta tiene una semana o menos."""
    fecha_dato = _fecha(fecha_dato)
    return fecha_dato is not None and (hoy - fecha_dato).days <= DIAS_VIGENCIA

def _dias(n: int) -> str:
    return f"{n} {'día' if n == 1 else 'días'}"

def _capitalizar(t: str) -> str:
    return t[:1].upper() + t[1:] if t else t

def alerta_fiado(fiado: Dict[str, Any], hoy: date) -> Optional[Alerta]:
    """
    Un fiado que lleva 30 días sin pagos (desde la venta o desde el último abono).
    Vuelve a avisar a los 60, 90… días: cada tramo de 30 días es una ocurrencia nueva.
    fiado: {id, persona, saldo, fecha, ultimo_pago}
    """
    if float(fiado["saldo"]) <= 0:
        return None
    desde = max(d for d in (_fecha(fiado["fecha"]), _fecha(fiado.get("ultimo_pago"))) if d)
    dias = (hoy - desde).days
    if dias < DIAS_FIADO:
        return None
    persona = fiado["persona"]
    pagado_antes = fiado.get("ultimo_pago") is not None
    return Alerta(
        tipo=TipoAlerta.FIADO_SIN_PAGAR.value,
        clave=f"FIADO_SIN_PAGAR:{fiado['id']}:{dias // DIAS_FIADO}",
        titulo=f"{persona} lleva {_dias(dias)} sin pagarte",
        mensaje=(
            f"Te debe {pesos(float(fiado['saldo']))}"
            + (" y su último abono fue hace " + _dias(dias) if pagado_antes else " desde la venta")
            + ". Si ya te pagó, anota el abono; si no, es buen momento para cobrarle."
        ),
        fecha_dato=hoy,
        prioridad=1 if dias >= 2 * DIAS_FIADO else 2,
        accion="Ver en Mis cuentas",
        ruta="/gestion/cuentas",
        datos={"fiado_id": fiado["id"], "saldo": float(fiado["saldo"]), "dias": dias},
    )

def alerta_deuda(deuda: Dict[str, Any], hoy: date) -> Optional[Alerta]:
    """
    Algo que debes vence en 3 días o menos, o ya venció.
    deuda: {id, persona, saldo, fecha_limite}
    """
    limite = _fecha(deuda.get("fecha_limite"))
    if limite is None or float(deuda["saldo"]) <= 0:
        return None
    faltan = (limite - hoy).days
    if faltan > DIAS_ANTES_DE_VENCER:
        return None
    persona = deuda["persona"]
    if faltan < 0:
        titulo = f"Tu deuda con {persona} venció hace {_dias(-faltan)}"
    elif faltan == 0:
        titulo = f"Tu deuda con {persona} vence hoy"
    else:
        titulo = f"Tu deuda con {persona} vence en {_dias(faltan)}"
    return Alerta(
        tipo=TipoAlerta.DEUDA_VENCE.value,
        clave=f"DEUDA_VENCE:{deuda['id']}",
        titulo=titulo,
        mensaje=f"Le debes {pesos(float(deuda['saldo']))}. Pagar a tiempo cuida tu nombre y tu próximo fiado.",
        fecha_dato=hoy,
        prioridad=1,
        accion="Ver en Mis cuentas",
        ruta="/gestion/cuentas",
        datos={"fiado_id": deuda["id"], "saldo": float(deuda["saldo"]), "fecha_limite": str(limite)},
    )

def alerta_inventario(item: Dict[str, Any], hoy: date) -> Optional[Alerta]:
    """
    Un producto bajo su mínimo, o que se agota en 7 días o menos según las ventas recientes.
    Una vez por producto, lote y semana mientras siga bajo.
    item: {producto_id, lote_id, producto, lote, cantidad, minimo, unidad, dias_agotamiento, calculado_en}
    """
    cantidad, minimo = float(item["cantidad"]), float(item["minimo"] or 0)
    bajo = minimo > 0 and cantidad <= minimo
    dias = item.get("dias_agotamiento")
    pronto = dias is not None and float(dias) <= DIAS_AGOTARSE and vigente(item.get("calculado_en"), hoy)
    if not (bajo or pronto):
        return None
    producto, unidad = _capitalizar(item["producto"]), item.get("unidad") or ""
    anio, semana, _ = hoy.isocalendar()
    if cantidad <= 0:
        titulo = f"Se acabó {item['producto']} en {item['lote']}"
    elif pronto:
        titulo = f"{producto} se agota en unos {_dias(max(1, round(float(dias))))} en {item['lote']}"
    else:
        titulo = f"{producto} está bajo el mínimo en {item['lote']}"
    return Alerta(
        tipo=TipoAlerta.INVENTARIO_BAJO.value,
        clave=f"INVENTARIO_BAJO:{item['producto_id']}:{item['lote_id']}:{anio}-{semana:02d}",
        titulo=titulo,
        mensaje=f"Te quedan {cantidad:g} {unidad}".strip() + (f"; tu mínimo es {minimo:g}." if minimo > 0 else "."),
        fecha_dato=hoy,
        prioridad=1 if cantidad <= 0 else 2,
        accion="Ver el inventario",
        ruta=f"/gestion/inventario?lote={item['lote_id']}",
        datos={"producto_id": item["producto_id"], "lote_id": item["lote_id"], "cantidad": cantidad, "minimo": minimo},
    )

def _lugar(tarjeta: Dict[str, Any], central: Optional[str]) -> str:
    referencia = tarjeta.get("referencia") or {}
    if tarjeta.get("alcance") in ("cercana", "otra_central") and referencia.get("nombre"):
        return referencia["nombre"]
    if tarjeta.get("alcance") == "ciudad":
        return "las centrales de tu ciudad"
    return central or "tu central"

def alertas_de_precio(
    tarjeta: Dict[str, Any],
    objetivos: Iterable[Dict[str, Any]],
    hoy: date,
    central: Optional[str] = None,
) -> List[Alerta]:
    """
    Las tres alertas de precio de un producto, a partir de la tarjeta de Panorama
    (VisualUseCases.mis_productos). Si el último boletín tiene más de una semana, ninguna.
    objetivos: [{id, producto, precio_kg}] activos de este producto.
    """
    historia = [h for h in (tarjeta.get("historia") or []) if h.get("precio")]
    if not tarjeta.get("tiene_datos") or not historia:
        return []
    semana = _fecha(historia[-1]["semana"])
    fecha_dato = semana + timedelta(days=6)
    if not vigente(fecha_dato, hoy):
        return []

    precio = float(historia[-1]["precio"])
    nombre = tarjeta["producto"]
    lugar = _lugar(tarjeta, central)
    alertas: List[Alerta] = []

    for objetivo in objetivos:
        meta = float(objetivo["precio_kg"])
        if precio >= meta:
            alertas.append(Alerta(
                tipo=TipoAlerta.PRECIO_OBJETIVO.value,
                clave=f"PRECIO_OBJETIVO:{objetivo['id']}",
                titulo=f"{_capitalizar(nombre)} llegó a tu precio: {pesos(precio)} el kilo",
                mensaje=f"En {lugar} se pagó en promedio {pesos(precio)} el kilo; tu objetivo era {pesos(meta)}.",
                fecha_dato=fecha_dato, prioridad=1, accion="Ver el precio", ruta="/panorama",
                datos={"objetivo_id": objetivo["id"], "precio": precio, "objetivo": meta},
            ))

    anteriores = [float(h["precio"]) for h in historia[-(SEMANAS_COSTUMBRE + 1):-1]]
    if len(anteriores) >= 8:
        costumbre = statistics.median(anteriores)
        pct = (precio / costumbre - 1) * 100
        if pct >= PCT_PRECIO_ALTO:
            alertas.append(Alerta(
                tipo=TipoAlerta.PRECIO_ALTO.value,
                clave=f"PRECIO_ALTO:{nombre}:{semana}",
                titulo=f"{_capitalizar(nombre)} está {round(pct)} % más caro que de costumbre",
                mensaje=(f"En {lugar} se pagó {pesos(precio)} el kilo esta semana; lo normal en los últimos "
                         f"meses fue cerca de {pesos(costumbre)}. Si tienes para vender, es buen momento."),
                fecha_dato=fecha_dato, prioridad=2, accion="Ver el precio", ruta="/panorama",
                datos={"precio": precio, "costumbre": round(costumbre), "pct": round(pct, 1)},
            ))

    candidatos = [
        p for p in (tarjeta.get("pronostico") or [])
        if p.get("alerta") and p.get("confiable", True) and p.get("precio_esperado")
    ]
    if candidatos:
        p = min(candidatos, key=lambda x: x["horizonte"])
        cambio = (float(p["precio_esperado"]) / precio - 1) * 100
        if abs(cambio) >= PCT_PRONOSTICO:
            sube = cambio > 0
            alertas.append(Alerta(
                tipo=TipoAlerta.PRONOSTICO_CAMBIO.value,
                clave=f"PRONOSTICO_CAMBIO:{nombre}:{p.get('semana_base') or semana}",
                titulo=f"{_capitalizar(nombre)} podría {'subir' if sube else 'bajar'} cerca de {abs(round(cambio))} %",
                mensaje=(f"El modelo prevé que en {p['horizonte']} {'semana' if p['horizonte'] == 1 else 'semanas'} "
                         f"el kilo esté cerca de {pesos(float(p['precio_esperado']))} en {lugar}. Es una estimación: "
                         + ("si puedes esperar para vender, podría convenirte." if sube
                            else "si tienes para vender, mira si te conviene hacerlo pronto.")),
                fecha_dato=fecha_dato, prioridad=2 if not sube else 3, accion="Ver el pronóstico", ruta="/panorama",
                datos={"precio": precio, "esperado": float(p["precio_esperado"]), "cambio_pct": round(cambio, 1),
                       "horizonte": p["horizonte"]},
            ))
    return alertas

def seleccionar(candidatas: Iterable[Alerta], ya_existen: Set[str], tope: int = TOPE_NUEVAS) -> List[Alerta]:
    """
    Las que no existen todavía, las más urgentes primero, como mucho `tope`.
    Las que no entran hoy no se pierden: si siguen siendo ciertas, entran en la próxima revisión.
    """
    vistas: Set[str] = set()
    nuevas = []
    for a in sorted(candidatas, key=lambda a: a.prioridad):
        if a.clave in ya_existen or a.clave in vistas:
            continue
        vistas.add(a.clave)
        nuevas.append(a)
    return nuevas[:tope]
