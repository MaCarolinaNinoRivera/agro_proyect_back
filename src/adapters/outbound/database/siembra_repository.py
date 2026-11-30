from datetime import date
from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.adapters.outbound.database.connection import get_engine
from src.domain.siembras_entities import Siembra, SiembraConRegistros
from src.ports.outbound.siembra_repository_port import SiembraRepositoryPort

_SQL_SIEMBRA = """
    SELECT
        s.id, s.usuario_id, s.producto_id, s.fecha_siembra, s.terreno, s.fecha_cierre,
        s.estado, s.notas, s.creado_en, s.actualizado_en,
        p.nombre, p.unidad_medida
    FROM inventario.siembras s
    INNER JOIN inventario.productos p ON p.id = s.producto_id
"""

def _a_siembra(fila) -> Siembra:
    return Siembra(
        id=fila[0],
        usuario_id=str(fila[1]),
        producto_id=fila[2],
        fecha_siembra=fila[3],
        terreno=fila[4],
        fecha_cierre=fila[5],
        estado=fila[6],
        notas=fila[7],
        creado_en=fila[8],
        actualizado_en=fila[9],
        producto_nombre=fila[10],
        producto_unidad=fila[11],
    )

def _decimal(valor) -> Optional[float]:
    return float(valor) if valor is not None else None

class PostgresSiembraRepository(SiembraRepositoryPort):
    """Tabla inventario.siembras."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar(self, siembra: Siembra) -> Siembra:
        query = text("""
            INSERT INTO inventario.siembras
                (usuario_id, producto_id, fecha_siembra, terreno, fecha_cierre, estado, notas)
            VALUES (:usuario_id, :producto_id, :fecha_siembra, :terreno, :fecha_cierre, :estado, :notas)
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            siembra.id = conexion.execute(query, {
                "usuario_id": siembra.usuario_id,
                "producto_id": siembra.producto_id,
                "terreno": siembra.terreno,
                "fecha_siembra": siembra.fecha_siembra,
                "fecha_cierre": siembra.fecha_cierre,
                "estado": siembra.estado,
                "notas": siembra.notas,
            }).scalar_one()
        return self.obtener(siembra.id, siembra.usuario_id) or siembra

    def obtener(self, siembra_id: int, usuario_id: str) -> Optional[Siembra]:
        query = text(_SQL_SIEMBRA + " WHERE s.id = :id AND s.usuario_id = :usuario_id;")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": siembra_id, "usuario_id": usuario_id}).fetchone()
        return _a_siembra(fila) if fila else None

    def listar(self, usuario_id, estado=None, producto_id=None) -> List[Siembra]:
        condiciones = ["s.usuario_id = :usuario_id"]
        params: dict = {"usuario_id": usuario_id}
        for columna, valor in (("s.estado", estado), ("s.producto_id", producto_id)):
            if valor is not None:
                nombre = f"p{len(params)}"
                condiciones.append(f"{columna} = :{nombre}")
                params[nombre] = valor
        query = text(
            _SQL_SIEMBRA
            + f" WHERE {' AND '.join(condiciones)}"
            + " ORDER BY (s.estado = 'ACTIVA') DESC, s.fecha_siembra DESC, s.id DESC;"
        )
        with self.engine.connect() as conexion:
            return [_a_siembra(f) for f in conexion.execute(query, params)]

    def actualizar(self, siembra: Siembra) -> Optional[Siembra]:
        query = text("""
            UPDATE inventario.siembras
            SET fecha_siembra = :fecha_siembra, terreno = :terreno, fecha_cierre = :fecha_cierre,
                estado = :estado, notas = :notas, actualizado_en = CURRENT_TIMESTAMP
            WHERE id = :id AND usuario_id = :usuario_id
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "id": siembra.id,
                "usuario_id": siembra.usuario_id,
                "fecha_siembra": siembra.fecha_siembra,
                "terreno": siembra.terreno,
                "fecha_cierre": siembra.fecha_cierre,
                "estado": siembra.estado,
                "notas": siembra.notas,
            }).fetchone()
        return self.obtener(siembra.id, siembra.usuario_id) if fila else None

    def eliminar(self, siembra_id: int, usuario_id: str) -> bool:
        params = {"id": siembra_id, "usuario_id": usuario_id}
        try:
            with self.engine.begin() as conexion:
                archivados = conexion.execute(text("""
                    SELECT EXISTS (SELECT 1 FROM inventario.movimientos_inventario_historico
                                   WHERE siembra_id = :id);
                """), params).scalar()
                if archivados:
                    raise SiembraConRegistros()
                return conexion.execute(text(
                    "DELETE FROM inventario.siembras WHERE id = :id AND usuario_id = :usuario_id;"
                ), params).rowcount > 0
        except IntegrityError as error:
            raise SiembraConRegistros() from error

    def inferir_para_movimiento(
        self, usuario_id: str, producto_id: int, motivo: str, en_fecha: date
    ) -> Optional[int]:
        """
        La repisa (lote) donde entra o sale el producto no importa: la siembra es del producto.
        COSECHA → la siembra ACTIVA más reciente de ese producto.
        VENTA   → la siembra más reciente (activa o cerrada) que ya tenga cosechas:
                  la papa se guarda y se vende semanas después del cierre.
        """
        params = {"usuario_id": usuario_id, "producto_id": producto_id, "fecha": en_fecha}
        base = """
            SELECT s.id FROM inventario.siembras s
            WHERE s.usuario_id = :usuario_id
              AND s.producto_id = :producto_id AND s.fecha_siembra <= :fecha
        """
        if motivo == "COSECHA":
            condicion = " AND s.estado = 'ACTIVA'"
        elif motivo == "VENTA":
            condicion = """
              AND EXISTS (
                  SELECT 1 FROM inventario.movimientos_inventario mi
                  WHERE mi.siembra_id = s.id AND mi.motivo_movimiento = 'COSECHA'
                    AND mi.anulado_en IS NULL
              )
            """
        else:
            return None
        query = text(base + condicion + " ORDER BY s.fecha_siembra DESC, s.id DESC LIMIT 1;")
        with self.engine.connect() as conexion:
            return conexion.execute(query, params).scalar()

    def stock_y_peso(self, producto_id: int, usuario_id: str) -> tuple:
        """
        (cantidad en todos los lotes del usuario, peso promedio de una unidad en kg).
        Las cantidades que puso la foto no cuentan: no son lo que el campesino tiene.
        """
        with self.engine.connect() as conexion:
            fila = conexion.execute(text("""
                SELECT (SELECT SUM(ia.cantidad_actual) FROM inventario.inventario_actual ia
                        JOIN inventario.lotes_finca lf ON lf.id = ia.lote_id
                        WHERE ia.producto_id = :p AND lf.usuario_id = :u AND NOT ia.cantidad_de_foto),
                       (SELECT peso_promedio_kg FROM inventario.productos WHERE id = :p);
            """), {"p": producto_id, "u": usuario_id}).fetchone()
        return (float(fila[0]) if fila[0] is not None else None, float(fila[1]) if fila[1] is not None else None)

    def registros(self, siembra_id: int, usuario_id: str) -> dict:
        params = {"id": siembra_id, "usuario_id": usuario_id}
        with self.engine.connect() as conexion:
            gastos = conexion.execute(text("""
                SELECT g.id, g.fecha, g.categoria, g.concepto, i.nombre,
                       g.cantidad, g.precio_unitario, g.valor_total
                FROM inventario.gastos g
                LEFT JOIN inventario.insumos i ON i.id = g.insumo_id
                WHERE g.siembra_id = :id AND g.usuario_id = :usuario_id AND g.anulado_en IS NULL
                ORDER BY g.fecha, g.id;
            """), params).fetchall()
            movimientos = conexion.execute(text("""
                SELECT mi.id, mi.creado_en, mi.tipo_movimiento, mi.motivo_movimiento,
                       mi.cantidad, mi.precio_unitario, mi.valor_total, mi.detalles->>'nota'
                FROM inventario.movimientos_completos mi   -- vigentes y archivados
                INNER JOIN inventario.siembras s ON s.id = mi.siembra_id
                WHERE mi.siembra_id = :id AND s.usuario_id = :usuario_id AND mi.anulado_en IS NULL
                ORDER BY mi.creado_en, mi.id;
            """), params).fetchall()
        return {
            "gastos": [
                {
                    "id": f[0],
                    "fecha": str(f[1]),
                    "categoria": f[2],
                    "concepto": f[3],
                    "insumo_nombre": f[4],
                    "cantidad": float(f[5]),
                    "precio_unitario": float(f[6]),
                    "valor_total": _decimal(f[7]),
                }
                for f in gastos
            ],
            "movimientos": [
                {
                    "id": f[0],
                    "creado_en": str(f[1]) if f[1] else None,
                    "tipo_movimiento": f[2],
                    "motivo_movimiento": f[3],
                    "cantidad": float(f[4]),
                    "precio_unitario": _decimal(f[5]),
                    "valor_total": _decimal(f[6]),
                    "nota": f[7],
                }
                for f in movimientos
            ],
        }
