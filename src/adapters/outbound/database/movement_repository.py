import base64
import json
from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.cuentas_repository import ajustar_fiado_tras_anular, insertar_fiado
from src.domain.anulacion import YaAnulado
from src.domain.cuentas_entities import FiadoNuevo
from src.domain.inventory_entities import MovimientoInventario, StockInsuficiente
from src.ports.outbound.movement_repository_port import MovementRepositoryPort

_SQL_DETALLE = """
    SELECT
        mi.id, mi.producto_id,
        p.nombre, p.categoria, p.unidad_medida, p.descripcion,
        mi.lote_id, lf.nombre, lf.ubicacion_descripcion,
        mi.usuario_id, mi.tipo_movimiento, mi.motivo_movimiento,
        mi.cantidad, mi.detalles, mi.creado_en,
        mi.precio_unitario, mi.valor_total,
        mi.siembra_id, mi.anulado_en, mi.motivo_anulacion, mi.fiado_id
    FROM inventario.movimientos_inventario mi
    INNER JOIN inventario.productos p ON mi.producto_id = p.id
    INNER JOIN inventario.lotes_finca lf ON mi.lote_id = lf.id
"""

_COLUMNAS = (
    "id, producto_id, lote_id, usuario_id, tipo_movimiento, "
    "motivo_movimiento, cantidad, detalles, creado_en, precio_unitario, valor_total, "
    "siembra_id, anulado_en, anulado_por, motivo_anulacion, fiado_id"
)

_VIGENTE = "mi.anulado_en IS NULL"

_SQL_POR_CLASIFICAR = """
    starts_with(COALESCE(mi.detalles->>'origen', ''), 'auditoria_ia') AND (
        mi.motivo_movimiento IN ('AJUSTE_CONTEO_IA', 'AJUSTE_INVENTARIO')
        OR (mi.tipo_movimiento = 'SALIDA'
            AND mi.motivo_movimiento IN ('COSECHA', 'COMPRA', 'DEVOLUCION', 'TRASLADO_ENTRADA'))
        OR (mi.tipo_movimiento = 'ENTRADA'
            AND mi.motivo_movimiento IN ('VENTA', 'CONSUMO_PROPIO', 'MERMA', 'VENCIMIENTO',
                                         'ROBO_PERDIDA', 'TRASLADO_SALIDA'))
    )
"""

_SQL_INSERTAR = """
    INSERT INTO inventario.movimientos_inventario (
        producto_id, lote_id, usuario_id, tipo_movimiento,
        motivo_movimiento, cantidad, precio_unitario, detalles, siembra_id, fiado_id
    )
    VALUES (
        :producto_id, :lote_id, :usuario_id, :tipo_movimiento,
        :motivo_movimiento, :cantidad, :precio_unitario, CAST(:detalles AS jsonb), :siembra_id, :fiado_id
    )
    RETURNING id, creado_en, valor_total;
"""

def _codificar_cursor(creado_en: datetime, movimiento_id: int) -> str:
    """Posición del último movimiento de la página: fecha + id (el id desempata)."""
    return base64.urlsafe_b64encode(f"{creado_en.isoformat()}|{movimiento_id}".encode()).decode()

def _decodificar_cursor(cursor: str) -> tuple[datetime, int]:
    """Lanza ValueError si el cursor fue alterado o no es válido."""
    try:
        fecha, movimiento_id = base64.urlsafe_b64decode(cursor.encode()).decode().rsplit("|", 1)
        return datetime.fromisoformat(fecha), int(movimiento_id)
    except Exception as error:
        raise ValueError("El cursor de paginación no es válido.") from error

def _filtro_dueno_lote(usuario_id: Optional[str]) -> tuple[str, dict]:
    """Un movimiento pertenece al dueño de su lote."""
    if not usuario_id:
        return "", {}
    return " AND lf.usuario_id = :usuario_id", {"usuario_id": usuario_id}

def _filtro_vigentes(incluir_anulados: bool) -> str:
    return "" if incluir_anulados else f" AND {_VIGENTE}"

def _decimal_o_none(valor) -> Optional[float]:
    return float(valor) if valor is not None else None

def _texto_o_none(valor) -> Optional[str]:
    """Evita que un usuario_id nulo se convierta en el texto 'None'."""
    return str(valor) if valor is not None else None

def _a_dict_detalle(fila) -> dict:
    return {
        "id": fila[0],
        "producto_id": fila[1],
        "producto_nombre": fila[2],
        "producto_categoria": fila[3],
        "unidad_medida": fila[4],
        "producto_descripcion": fila[5],
        "lote_id": fila[6],
        "lote_nombre": fila[7],
        "ubicacion_descripcion": fila[8],
        "usuario_id": _texto_o_none(fila[9]),
        "tipo_movimiento": fila[10],
        "motivo_movimiento": fila[11],
        "cantidad": float(fila[12]),
        "detalles": fila[13],
        "creado_en": str(fila[14]) if fila[14] else None,
        "precio_unitario": _decimal_o_none(fila[15]),
        "valor_total": _decimal_o_none(fila[16]),
        "siembra_id": fila[17],
        "anulado": fila[18] is not None,
        "anulado_en": str(fila[18]) if fila[18] else None,
        "motivo_anulacion": fila[19],
        "fiado_id": fila[20],
    }

def _a_movimiento(fila) -> MovimientoInventario:
    return MovimientoInventario(
        id=fila[0],
        producto_id=fila[1],
        lote_id=fila[2],
        usuario_id=_texto_o_none(fila[3]),
        tipo_movimiento=fila[4],
        motivo_movimiento=fila[5],
        cantidad=float(fila[6]),
        detalles=fila[7],
        creado_en=fila[8],
        precio_unitario=_decimal_o_none(fila[9]),
        valor_total=_decimal_o_none(fila[10]),
        siembra_id=fila[11],
        anulado_en=fila[12],
        anulado_por=_texto_o_none(fila[13]),
        motivo_anulacion=fila[14],
        fiado_id=fila[15],
    )

def _aplicar_delta(conexion: Connection, producto_id: int, lote_id: int, delta: float) -> float:
    """
    Suma delta al inventario del lote dentro de la transacción abierta y devuelve el stock nuevo.
    Lanza StockInsuficiente si el resultado quedaría por debajo de cero.
    """
    ids = {"producto_id": producto_id, "lote_id": lote_id}
    fila = conexion.execute(text("""
        UPDATE inventario.inventario_actual
        SET cantidad_actual = cantidad_actual + :delta,
            actualizado_en = CURRENT_TIMESTAMP
        WHERE producto_id = :producto_id AND lote_id = :lote_id
          AND cantidad_actual + :delta >= 0
        RETURNING cantidad_actual;
    """), {**ids, "delta": delta}).fetchone()
    if fila:
        return float(fila[0])

    actual = conexion.execute(text("""
        SELECT cantidad_actual FROM inventario.inventario_actual
        WHERE producto_id = :producto_id AND lote_id = :lote_id
        FOR UPDATE;
    """), ids).fetchone()
    disponible = float(actual[0]) if actual else 0.0
    if actual or delta < 0:
        raise StockInsuficiente(disponible, abs(delta))
    return float(conexion.execute(text("""
        INSERT INTO inventario.inventario_actual (producto_id, lote_id, cantidad_actual, umbral_minimo)
        VALUES (:producto_id, :lote_id, :delta, 0)
        ON CONFLICT (producto_id, lote_id) DO UPDATE
            SET cantidad_actual = inventario_actual.cantidad_actual + EXCLUDED.cantidad_actual,
                actualizado_en = CURRENT_TIMESTAMP
        RETURNING cantidad_actual;
    """), {**ids, "delta": delta}).scalar_one())

class PostgresMovementRepository(MovementRepositoryPort):
    """Tabla inventario.movimientos_inventario. Los movimientos no se borran: se anulan."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def registrar_movimiento(self, movimiento: MovimientoInventario) -> MovimientoInventario:
        with self.engine.begin() as conexion:
            fila = conexion.execute(text(_SQL_INSERTAR), self._params(movimiento)).fetchone()
        if fila:
            movimiento.id = fila[0]
            movimiento.creado_en = fila[1]
            movimiento.valor_total = _decimal_o_none(fila[2])
        return movimiento

    def registrar_y_aplicar_al_stock(
        self,
        movimiento: MovimientoInventario,
        delta: float,
        fiado: Optional[FiadoNuevo] = None,
        persona_id: Optional[int] = None,
    ) -> tuple[MovimientoInventario, float]:
        """
        Registra el movimiento y actualiza el inventario del lote en una sola transacción:
        o se hacen las dos cosas, o ninguna. Si es una venta fiada, su fiado va en la misma
        transacción: una venta nunca queda a medias.
        """
        with self.engine.begin() as conexion:
            stock_nuevo = _aplicar_delta(conexion, movimiento.producto_id, movimiento.lote_id, delta)
            if fiado is not None:
                movimiento.fiado_id = insertar_fiado(conexion, fiado, persona_id)
            movimiento.detalles = {
                **(movimiento.detalles or {}),
                "stock_anterior": round(stock_nuevo - delta, 2),
                "stock_nuevo": round(stock_nuevo, 2),
            }
            fila = conexion.execute(text(_SQL_INSERTAR), self._params(movimiento)).fetchone()

        movimiento.id, movimiento.creado_en = fila[0], fila[1]
        movimiento.valor_total = _decimal_o_none(fila[2])
        return movimiento, stock_nuevo

    def anular_y_revertir_stock(
        self, movimiento_id: int, anulado_por: str, motivo: str, delta: float
    ) -> tuple[MovimientoInventario, float]:
        """
        Anula el movimiento y deshace su efecto en el inventario, en una sola transacción.
        delta es lo contrario de lo que hizo el movimiento (una venta de 5 → +5).
        Lanza YaAnulado si otro lo anuló antes, y StockInsuficiente si deshacer una
        entrada dejaría el inventario en negativo (ya salió parte de lo que entró).
        """
        with self.engine.begin() as conexion:
            fila = conexion.execute(text("""
                SELECT producto_id, lote_id, fiado_id FROM inventario.movimientos_inventario
                WHERE id = :id AND anulado_en IS NULL
                FOR UPDATE;
            """), {"id": movimiento_id}).fetchone()
            if not fila:
                raise YaAnulado("Este movimiento")
            fiado_id = fila[2]

            stock_nuevo = _aplicar_delta(conexion, fila[0], fila[1], delta)
            fila = conexion.execute(text("""
                UPDATE inventario.movimientos_inventario
                SET anulado_en = CURRENT_TIMESTAMP,
                    anulado_por = :anulado_por,
                    motivo_anulacion = :motivo,
                    detalles = COALESCE(detalles, '{}'::jsonb) || jsonb_build_object(
                        'anulacion', jsonb_build_object(
                            'stock_anterior', CAST(:stock_anterior AS numeric),
                            'stock_nuevo', CAST(:stock_nuevo AS numeric)
                        )
                    )
                WHERE id = :id
                RETURNING """ + _COLUMNAS + ";"), {
                "id": movimiento_id,
                "anulado_por": anulado_por,
                "motivo": motivo,
                "stock_anterior": round(stock_nuevo - delta, 2),
                "stock_nuevo": round(stock_nuevo, 2),
            }).fetchone()
            if fiado_id is not None:
                ajustar_fiado_tras_anular(conexion, fiado_id, anulado_por, motivo)
        return _a_movimiento(fila), stock_nuevo

    def obtener_todos_los_movimientos(
        self, usuario_id: Optional[str] = None, incluir_anulados: bool = False
    ) -> list:
        filtro, params = _filtro_dueno_lote(usuario_id)
        query = text(
            _SQL_DETALLE
            + f" WHERE TRUE{filtro}{_filtro_vigentes(incluir_anulados)} ORDER BY mi.creado_en DESC;"
        )
        with self.engine.connect() as conexion:
            return [_a_dict_detalle(f) for f in conexion.execute(query, params)]

    def obtener_movimiento_por_id(self, movimiento_id: int, usuario_id: Optional[str] = None) -> Optional[dict]:
        """Incluye anulados: para mostrarlos y para saber si ya estaba anulado."""
        filtro, params = _filtro_dueno_lote(usuario_id)
        query = text(_SQL_DETALLE + f" WHERE mi.id = :id{filtro};")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": movimiento_id, **params}).fetchone()
        return _a_dict_detalle(fila) if fila else None

    def obtener_movimientos_por_lote(self, lote_id: int, incluir_anulados: bool = False) -> list:
        query = text(
            _SQL_DETALLE
            + f" WHERE mi.lote_id = :lote_id{_filtro_vigentes(incluir_anulados)} ORDER BY mi.creado_en DESC;"
        )
        with self.engine.connect() as conexion:
            return [_a_dict_detalle(f) for f in conexion.execute(query, {"lote_id": lote_id})]

    def buscar_movimientos(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        tipo: Optional[str] = None,
        por_clasificar: bool = False,
        limite: int = 50,
        cursor: Optional[str] = None,
        siembra_id: Optional[int] = None,
        incluir_anulados: bool = False,
    ) -> dict:
        """
        Una página de movimientos, los más recientes primero, con los filtros aplicados
        en la base de datos.

        Paginación por cursor: cada página pide "los anteriores a este movimiento".
        A diferencia de "página 2, 3…", no se repiten ni se saltan movimientos si
        llegan nuevos mientras el usuario navega.

        En la primera página (sin cursor) también devuelve los totales.
        Los anulados no aparecen ni cuentan, salvo que se pida incluir_anulados.
        """
        base = ["lf.usuario_id = :usuario_id"]
        if not incluir_anulados:
            base.append(_VIGENTE)
        params: dict = {"usuario_id": usuario_id, "limite": limite + 1}
        if lote_id:
            base.append("mi.lote_id = :lote_id")
            params["lote_id"] = lote_id

        filtros = list(base)
        if tipo:
            filtros.append("mi.tipo_movimiento = :tipo")
            params["tipo"] = tipo
        if siembra_id:
            filtros.append("mi.siembra_id = :siembra_id")
            params["siembra_id"] = siembra_id
        if por_clasificar:
            filtros.append(f"({_SQL_POR_CLASIFICAR}) AND {_VIGENTE}")

        pagina = list(filtros)
        if cursor:
            params["cursor_fecha"], params["cursor_id"] = _decodificar_cursor(cursor)
            pagina.append("(mi.creado_en, mi.id) < (:cursor_fecha, :cursor_id)")

        consulta = text(
            _SQL_DETALLE
            + f" WHERE {' AND '.join(pagina)}"
            + " ORDER BY mi.creado_en DESC, mi.id DESC LIMIT :limite;"
        )
        with self.engine.connect() as conexion:
            filas = conexion.execute(consulta, params).fetchall()

            hay_mas = len(filas) > limite
            filas = filas[:limite]
            resultado = {
                "items": [_a_dict_detalle(f) for f in filas],
                "hay_mas": hay_mas,
                "siguiente_cursor": _codificar_cursor(filas[-1][14], filas[-1][0]) if hay_mas else None,
            }

            if not cursor:
                extra = [f for f in filtros if f not in base]
                total_filtro = f"COUNT(*) FILTER (WHERE {' AND '.join(extra)})" if extra else "COUNT(*)"
                fila = conexion.execute(text(f"""
                    SELECT {total_filtro},
                           COUNT(*) FILTER (WHERE ({_SQL_POR_CLASIFICAR}) AND {_VIGENTE})
                    FROM inventario.movimientos_inventario mi
                    INNER JOIN inventario.lotes_finca lf ON mi.lote_id = lf.id
                    WHERE {' AND '.join(base)};
                """), params).fetchone()
                resultado["total"] = fila[0]
                resultado["por_clasificar"] = fila[1]

        return resultado

    def obtener_movimientos_por_lote_desde(self, lote_id: int, desde: date) -> List[MovimientoInventario]:
        """Para análisis y tendencias: nunca incluye anulados."""
        query = text(f"""
            SELECT {_COLUMNAS}
            FROM inventario.movimientos_inventario
            WHERE lote_id = :lote_id AND creado_en >= :desde AND anulado_en IS NULL
            ORDER BY creado_en ASC;
        """)
        with self.engine.connect() as conexion:
            filas = conexion.execute(query, {"lote_id": lote_id, "desde": desde}).fetchall()
        return [_a_movimiento(f) for f in filas]

    def marcar_corregidos_por_historial(self, historial_id: int, producto_ids: List[int]) -> int:
        """
        Cuando el usuario corrige lo que detectó la IA, los movimientos de ese análisis para los
        productos corregidos no fueron ventas ni pérdidas reales: pasan a AJUSTE_MANUAL (y dejan
        de aparecer "por clasificar"), conservando el motivo original en los detalles.
        Un ajuste no pertenece a ninguna siembra, así que se suelta de la suya.
        """
        if not producto_ids:
            return 0
        query = text("""
            UPDATE inventario.movimientos_inventario
            SET motivo_movimiento = 'AJUSTE_MANUAL',
                siembra_id = NULL,
                detalles = COALESCE(detalles, '{}'::jsonb)
                           || jsonb_build_object('corregido_por_usuario', true, 'motivo_original', motivo_movimiento)
            WHERE detalles ? 'historial_deteccion_id'          -- permite usar el índice ix_movimientos_historial_ia
              AND detalles->>'historial_deteccion_id' = CAST(:historial_id AS text)
              AND starts_with(COALESCE(detalles->>'origen', ''), 'auditoria_ia')
              AND producto_id = ANY(:producto_ids)
              AND anulado_en IS NULL
              AND NOT COALESCE((detalles->>'corregido_por_usuario')::boolean, false)
        """)
        with self.engine.begin() as conexion:
            resultado = conexion.execute(query, {"historial_id": historial_id, "producto_ids": list(producto_ids)})
        return resultado.rowcount or 0

    def actualizar_movimiento(
        self,
        movimiento_id: int,
        motivo_movimiento: Optional[str] = None,
        detalles: Optional[dict] = None,
        precio_unitario: Optional[float] = None,
        actualizar_precio: bool = False,
        siembra_id: Optional[int] = None,
        actualizar_siembra: bool = False,
    ) -> Optional[MovimientoInventario]:
        """
        Corrige el motivo y/o los detalles. Si actualizar_precio es True, el precio
        se reemplaza por precio_unitario (None lo borra, ej. al pasar de VENTA a MERMA).
        Igual con la siembra (actualizar_siembra). Un movimiento anulado no se edita.
        """
        query = text(f"""
            UPDATE inventario.movimientos_inventario
            SET motivo_movimiento = COALESCE(:motivo_movimiento, motivo_movimiento),
                detalles = COALESCE(CAST(:detalles AS jsonb), detalles),
                precio_unitario = CASE WHEN :actualizar_precio THEN :precio_unitario
                                       ELSE precio_unitario END,
                siembra_id = CASE WHEN :actualizar_siembra THEN :siembra_id
                                  ELSE siembra_id END
            WHERE id = :id AND anulado_en IS NULL
            RETURNING {_COLUMNAS};
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "id": movimiento_id,
                "motivo_movimiento": motivo_movimiento,
                "detalles": json.dumps(detalles) if detalles is not None else None,
                "precio_unitario": precio_unitario,
                "actualizar_precio": actualizar_precio,
                "siembra_id": siembra_id,
                "actualizar_siembra": actualizar_siembra,
            }).fetchone()
        return _a_movimiento(fila) if fila else None

    @staticmethod
    def _params(movimiento: MovimientoInventario) -> dict:
        return {
            "producto_id": movimiento.producto_id,
            "lote_id": movimiento.lote_id,
            "usuario_id": movimiento.usuario_id,
            "tipo_movimiento": movimiento.tipo_movimiento,
            "motivo_movimiento": movimiento.motivo_movimiento,
            "cantidad": movimiento.cantidad,
            "precio_unitario": movimiento.precio_unitario,
            "detalles": json.dumps(movimiento.detalles) if movimiento.detalles is not None else None,
            "siembra_id": movimiento.siembra_id,
            "fiado_id": movimiento.fiado_id,
        }
