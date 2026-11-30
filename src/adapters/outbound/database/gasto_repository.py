from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.cuentas_repository import ajustar_fiado_tras_anular, insertar_fiado
from src.domain.anulacion import YaAnulado
from src.domain.cuentas_entities import FiadoNuevo
from src.domain.costos_entities import Gasto
from src.ports.outbound.costos_repository_ports import GastoRepositoryPort

_COLUMNAS = (
    "g.id, g.usuario_id, g.categoria, g.precio_unitario, g.cantidad, g.lote_id, g.producto_id, "
    "g.insumo_id, g.concepto, g.fecha, g.valor_total, g.creado_en, "
    "g.siembra_id, g.anulado_en, g.anulado_por, g.motivo_anulacion, g.fiado_id"
)
_N_COLUMNAS = 17

def _a_gasto(fila) -> Gasto:
    return Gasto(
        id=fila[0],
        usuario_id=str(fila[1]),
        categoria=fila[2],
        precio_unitario=float(fila[3]),
        cantidad=float(fila[4]),
        lote_id=fila[5],
        producto_id=fila[6],
        insumo_id=fila[7],
        concepto=fila[8],
        fecha=fila[9],
        valor_total=float(fila[10]) if fila[10] is not None else None,
        creado_en=fila[11],
        siembra_id=fila[12],
        anulado_en=fila[13],
        anulado_por=str(fila[14]) if fila[14] is not None else None,
        motivo_anulacion=fila[15],
        fiado_id=fila[16],
    )

def _filtros(
    usuario_id, lote_id, producto_id, desde, hasta, siembra_id=None, incluir_anulados=False
) -> tuple[str, dict]:
    condiciones = ["g.usuario_id = :usuario_id"]
    if not incluir_anulados:
        condiciones.append("g.anulado_en IS NULL")
    params: dict = {"usuario_id": usuario_id}
    for columna, valor, operador in (
        ("g.lote_id", lote_id, "="),
        ("g.producto_id", producto_id, "="),
        ("g.siembra_id", siembra_id, "="),
        ("g.fecha", desde, ">="),
        ("g.fecha", hasta, "<="),
    ):
        if valor is not None:
            nombre = f"p{len(params)}"
            condiciones.append(f"{columna} {operador} :{nombre}")
            params[nombre] = valor
    return " AND ".join(condiciones), params

class PostgresGastoRepository(GastoRepositoryPort):
    """Tabla inventario.gastos. Los gastos no se borran: se anulan."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar(self, gasto: Gasto) -> Gasto:
        return self.guardar_varios([gasto])[0]

    def guardar_varios(
        self, gastos: List[Gasto], fiado: Optional[FiadoNuevo] = None, persona_id: Optional[int] = None
    ) -> List[Gasto]:
        """
        Guarda uno o varios gastos (un gasto repartido entre siembras) en una sola transacción.
        Si quedó debiendo, el fiado se crea en la misma transacción y todos apuntan a él.
        """
        query = text(f"""
            INSERT INTO inventario.gastos AS g
                (usuario_id, lote_id, producto_id, siembra_id, categoria, insumo_id, concepto,
                 cantidad, precio_unitario, fecha, fiado_id)
            VALUES (:usuario_id, :lote_id, :producto_id, :siembra_id, :categoria, :insumo_id, :concepto,
                    :cantidad, :precio_unitario, COALESCE(:fecha, CURRENT_DATE), :fiado_id)
            RETURNING {_COLUMNAS};
        """)
        with self.engine.begin() as conexion:
            fiado_id = insertar_fiado(conexion, fiado, persona_id) if fiado is not None else None
            return [
                _a_gasto(conexion.execute(query, {**self._params(g), "fiado_id": fiado_id}).fetchone())
                for g in gastos
            ]

    def listar(
        self, usuario_id, lote_id=None, producto_id=None, desde=None, hasta=None,
        siembra_id=None, incluir_anulados=False,
    ) -> List[dict]:
        """Gastos con los nombres del lote, producto, insumo y la fecha de su siembra; más recientes primero."""
        condicion, params = _filtros(
            usuario_id, lote_id, producto_id, desde, hasta, siembra_id, incluir_anulados
        )
        query = text(f"""
            SELECT {_COLUMNAS}, l.nombre, p.nombre, i.nombre, i.unidad_medida, s.fecha_siembra, s.terreno
            FROM inventario.gastos g
            LEFT JOIN inventario.lotes_finca l ON l.id = g.lote_id
            LEFT JOIN inventario.productos p ON p.id = g.producto_id
            LEFT JOIN inventario.insumos i ON i.id = g.insumo_id
            LEFT JOIN inventario.siembras s ON s.id = g.siembra_id
            WHERE {condicion}
            ORDER BY g.fecha DESC, g.id DESC;
        """)
        with self.engine.connect() as conexion:
            filas = conexion.execute(query, params).fetchall()
        n = _N_COLUMNAS
        return [
            {
                **vars(_a_gasto(f)),
                "anulado": f[13] is not None,
                "lote_nombre": f[n],
                "producto_nombre": f[n + 1],
                "insumo_nombre": f[n + 2],
                "insumo_unidad": f[n + 3],
                "siembra_fecha": str(f[n + 4]) if f[n + 4] else None,
                "siembra_terreno": f[n + 5],
            }
            for f in filas
        ]

    def obtener(self, gasto_id: int, usuario_id: str) -> Optional[Gasto]:
        """Incluye anulados: para mostrarlos y para saber si ya estaba anulado."""
        query = text(f"""
            SELECT {_COLUMNAS} FROM inventario.gastos g
            WHERE g.id = :id AND g.usuario_id = :usuario_id;
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": gasto_id, "usuario_id": usuario_id}).fetchone()
        return _a_gasto(fila) if fila else None

    def actualizar(self, gasto: Gasto) -> Optional[Gasto]:
        """Un gasto anulado no se edita."""
        query = text(f"""
            UPDATE inventario.gastos AS g
            SET lote_id = :lote_id, producto_id = :producto_id, siembra_id = :siembra_id,
                categoria = :categoria, insumo_id = :insumo_id, concepto = :concepto,
                cantidad = :cantidad, precio_unitario = :precio_unitario,
                fecha = COALESCE(:fecha, g.fecha)
            WHERE g.id = :id AND g.usuario_id = :usuario_id AND g.anulado_en IS NULL
            RETURNING {_COLUMNAS};
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {**self._params(gasto), "id": gasto.id}).fetchone()
        return _a_gasto(fila) if fila else None

    def anular(self, gasto_id: int, usuario_id: str, motivo: str) -> Optional[Gasto]:
        """
        Reemplaza a eliminar(). Devuelve None si el gasto no existe (o no es del usuario)
        y lanza YaAnulado si ya estaba anulado.
        """
        params = {"id": gasto_id, "usuario_id": usuario_id, "motivo": motivo}
        with self.engine.begin() as conexion:
            fila = conexion.execute(text(f"""
                UPDATE inventario.gastos AS g
                SET anulado_en = CURRENT_TIMESTAMP, anulado_por = :usuario_id,
                    motivo_anulacion = :motivo
                WHERE g.id = :id AND g.usuario_id = :usuario_id AND g.anulado_en IS NULL
                RETURNING {_COLUMNAS};
            """), params).fetchone()
            if fila:
                gasto = _a_gasto(fila)
                if gasto.fiado_id is not None:
                    ajustar_fiado_tras_anular(conexion, gasto.fiado_id, usuario_id, motivo)
                return gasto
            existe = conexion.execute(text("""
                SELECT 1 FROM inventario.gastos WHERE id = :id AND usuario_id = :usuario_id;
            """), params).fetchone()
        if existe:
            raise YaAnulado("Este gasto")
        return None

    def resumen(
        self, usuario_id, lote_id=None, producto_id=None, desde=None, hasta=None,
        siembra_id=None, incluir_casa=False,
    ) -> List[dict]:
        """
        Total gastado por categoría (para gráficas y para el costo de producción).
        Sin anulados. Sin "Gastos de la casa", salvo que se pidan: no son costo de producción.
        """
        condicion, params = _filtros(usuario_id, lote_id, producto_id, desde, hasta, siembra_id)
        if not incluir_casa:
            condicion += " AND g.categoria <> 'CASA'"
        query = text(f"""
            SELECT g.categoria, COUNT(*), SUM(g.valor_total)
            FROM inventario.gastos g
            WHERE {condicion}
            GROUP BY g.categoria
            ORDER BY SUM(g.valor_total) DESC;
        """)
        with self.engine.connect() as conexion:
            filas = conexion.execute(query, params).fetchall()
        return [{"categoria": f[0], "cantidad_gastos": f[1], "total": float(f[2] or 0)} for f in filas]

    @staticmethod
    def _params(gasto: Gasto) -> dict:
        return {
            "usuario_id": gasto.usuario_id,
            "lote_id": gasto.lote_id,
            "producto_id": gasto.producto_id,
            "siembra_id": gasto.siembra_id,
            "categoria": gasto.categoria,
            "insumo_id": gasto.insumo_id,
            "concepto": gasto.concepto,
            "cantidad": gasto.cantidad,
            "precio_unitario": gasto.precio_unitario,
            "fecha": gasto.fecha,
        }
