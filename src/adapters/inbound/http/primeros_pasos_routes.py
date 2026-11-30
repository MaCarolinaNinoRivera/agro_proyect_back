from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import text

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.outbound.database.connection import get_engine

router = APIRouter(prefix="/api/v1/primeros-pasos", tags=["Primeros pasos"])

_CONTEOS = text("""
    SELECT
        (SELECT COUNT(*) FROM inventario.lotes_finca l WHERE l.usuario_id = :u)                    AS lotes,
        (SELECT COUNT(*) FROM inventario.productos p WHERE p.usuario_id = :u)                     AS productos,
        (SELECT COUNT(*) FROM inventario.productos p
          WHERE p.usuario_id = :u
            AND (NOT p.unidad_confirmada OR COALESCE(btrim(p.unidad_medida), '') = ''))         AS productos_por_confirmar,
        (SELECT COUNT(*) FROM inventario.inventario_actual ia
           JOIN inventario.productos p ON p.id = ia.producto_id
          WHERE p.usuario_id = :u AND ia.cantidad_actual > 0 AND NOT ia.cantidad_de_foto
            AND p.unidad_confirmada)                                                            AS con_stock,
        (SELECT COUNT(*) FROM inventario.inventario_actual ia
           JOIN inventario.productos p ON p.id = ia.producto_id
          WHERE p.usuario_id = :u AND ia.cantidad_de_foto)                                      AS stock_de_foto,
        (SELECT COUNT(*) FROM inventario.insumos i WHERE i.usuario_id = :u AND i.activo)          AS insumos,
        (SELECT COUNT(*) FROM inventario.gastos g
          WHERE g.usuario_id = :u AND g.anulado_en IS NULL)                                       AS gastos,
        (SELECT COUNT(*) FROM inventario.siembras s WHERE s.usuario_id = :u)                      AS siembras,
        (SELECT COUNT(*) FROM inventario.movimientos_inventario m
          WHERE m.usuario_id = :u AND m.tipo_movimiento = 'SALIDA' AND m.motivo_movimiento = 'VENTA'
            AND m.anulado_en IS NULL)                                                             AS ventas,
        (SELECT COUNT(*) FROM inventario.lecciones_vistas v
          WHERE v.usuario_id = :u AND v.clave = 'PLATA_QUE_SE_MUEVE')                             AS vio_cuentas,
        (SELECT COUNT(*) FROM inventario.recetas_cultivo r WHERE r.usuario_id = :u)               AS recetas,
        (SELECT COUNT(*) FROM analitica.tendencias_productos t
           JOIN inventario.productos p ON p.id = t.producto_id
          WHERE p.usuario_id = :u)                                                                AS analisis
""")

def _plural(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"

def _pasos(c: dict) -> list:
    """
    Los pasos en el orden en que el campesino arma su finca en la app: dónde guarda, qué tiene,
    cuánto tiene, qué gasta, qué siembra, qué vende y cómo le va.
    (clave, título, descripción, ruta, hecho, detalle)
    """
    por_confirmar, de_foto = c["productos_por_confirmar"], c["stock_de_foto"]
    return [
        ("lotes", "Crea tus lotes",
         "Las repisas, estantes o bodegas donde guardas tus productos.",
         "/gestion/lotes", c["lotes"] > 0, _plural(c["lotes"], "lote", "lotes")),
        ("productos", "Registra tus productos y cómo se mide cada uno",
         "Hay dos formas: a mano, en Productos, o con una foto en «Analizar inventario», donde la IA "
         "los crea sola. La foto no sabe si algo se mide en kg, arroba o bulto: después confírmalo en Productos.",
         "/gestion/productos", c["productos"] > 0 and por_confirmar == 0,
         _plural(c["productos"], "producto", "productos")
         + (f", {_plural(por_confirmar, 'por confirmar', 'por confirmar')}" if por_confirmar else "")),
        ("inventario", "Di cuánto tienes y cuál es tu mínimo",
         "En Inventario por lote, la cantidad real de cada producto y el mínimo para que la app te avise. "
         "La foto cuenta cuántas veces aparece algo, no cuánto pesa.",
         "/gestion/inventario", c["con_stock"] > 0,
         _plural(c["con_stock"], "producto con cantidad", "productos con cantidad")
         + (f"; {_plural(de_foto, 'cantidad viene', 'cantidades vienen')} de la foto: revísala{'s' if de_foto != 1 else ''}"
            if de_foto else "")),
        ("gastos", "Registra tus insumos y tus gastos",
         "Lo que compras para producir (abono, semilla) y lo que pagas: jornales, fletes, empaques.",
         "/gestion/gastos", c["gastos"] > 0,
         _plural(c["gastos"], "gasto", "gastos") + (f", {_plural(c['insumos'], 'insumo', 'insumos')}" if c["insumos"] else "")),
        ("siembras", "Crea tu primera siembra",
         "Cada siembra lleva su cuenta: lo que gastas, cosechas y vendes en ella.",
         "/gestion/siembras", c["siembras"] > 0, _plural(c["siembras"], "siembra", "siembras")),
        ("cuentas", "Registra tus ventas y revisa Mis cuentas",
         "Cada venta con su precio en Movimientos (si te quedan debiendo, también). Luego mira quién "
         "te debe y lo que entró y salió.",
         "/gestion/cuentas" if c["ventas"] > 0 else "/gestion/movimientos",
         c["ventas"] > 0 and c["vio_cuentas"] > 0,
         _plural(c["ventas"], "venta", "ventas") + ("" if c["vio_cuentas"] or not c["ventas"] else "; falta abrir Mis cuentas")),
        ("analisis", "Mira tus tendencias y el mercado",
         "Con todo lo anterior, la app calcula tus tendencias y te da consejos.",
         "/tendencias", c["analisis"] > 0, None),
    ]

def _opcionales(c: dict) -> list:
    return [
        ("recetas", "Crea la receta de tus cultivos",
         "Qué insumos lleva cada cultivo, para saber qué comprar antes de sembrar.",
         "/gestion/productos", c["recetas"] > 0, _plural(c["recetas"], "receta", "recetas")),
    ]

_ALTERNAS = {
    "productos": ("/inventario", "Crearlos con una foto"),
}

def _a_dict(pasos: list, hay_lotes: bool, siguiente: Optional[str]) -> list:
    return [
        {
            "clave": clave, "titulo": titulo, "descripcion": descripcion, "ruta": ruta,
            "ruta_alterna": _ALTERNAS.get(clave, (None, None))[0],
            "titulo_alterna": _ALTERNAS.get(clave, (None, None))[1],
            "hecho": hecho, "detalle": detalle,
            "siguiente": clave == siguiente,
            "bloqueado": clave != "lotes" and not hay_lotes,
        }
        for clave, titulo, descripcion, ruta, hecho, detalle in pasos
    ]

@router.get("")
def primeros_pasos(usuario_id: str = Depends(obtener_usuario_id_actual)):
    """Avance del usuario en la configuración inicial, paso a paso."""
    with get_engine().connect() as conexion:
        fila = conexion.execute(_CONTEOS, {"u": usuario_id}).mappings().one()
    c = {k: int(v or 0) for k, v in fila.items()}
    pasos = _pasos(c)
    siguiente = next((clave for clave, *_, hecho, _ in pasos if not hecho), None)
    lista = _a_dict(pasos, c["lotes"] > 0, siguiente)
    hechos = sum(p["hecho"] for p in lista)
    return {
        "pasos": lista,
        "hechos": hechos,
        "total": len(lista),
        "completo": hechos == len(lista),
        "opcionales": _a_dict(_opcionales(c), c["lotes"] > 0, None),
    }

@router.get("/por-confirmar")
def por_confirmar(usuario_id: str = Depends(obtener_usuario_id_actual)):
    """
    Lo que creó la foto y el campesino todavía no ha revisado:
    - productos con la unidad por confirmar (para marcarlos en Productos);
    - cantidades que puso la foto (para marcarlas en Inventario por lote).
    """
    with get_engine().connect() as conexion:
        productos = conexion.execute(text("""
            SELECT id, nombre FROM inventario.productos
            WHERE usuario_id = :u AND (NOT unidad_confirmada OR COALESCE(btrim(unidad_medida), '') = '')
            ORDER BY nombre;
        """), {"u": usuario_id}).fetchall()
        cantidades = conexion.execute(text("""
            SELECT ia.id, ia.producto_id, ia.lote_id FROM inventario.inventario_actual ia
            JOIN inventario.productos p ON p.id = ia.producto_id
            WHERE p.usuario_id = :u AND ia.cantidad_de_foto;
        """), {"u": usuario_id}).fetchall()
    return {
        "productos": [{"id": f[0], "nombre": f[1]} for f in productos],
        "cantidades_de_foto": [{"inventario_id": f[0], "producto_id": f[1], "lote_id": f[2]} for f in cantidades],
    }
