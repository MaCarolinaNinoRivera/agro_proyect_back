from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.database.insumo_repository import a_insumo
from src.domain.costos_entities import InsumoReceta, RecetaCultivo
from src.ports.outbound.costos_repository_ports import RecetaRepositoryPort

_COLUMNAS_INSUMO = (
    "i.id, i.usuario_id, i.nombre, i.categoria, i.unidad_medida, i.contenido_por_unidad, "
    "i.unidad_contenido, i.ultimo_precio_unitario, i.descripcion, i.activo, i.creado_en, i.actualizado_en"
)

class PostgresRecetaRepository(RecetaRepositoryPort):
    """Tablas inventario.recetas_cultivo (encabezado) e inventario.insumos_por_producto (líneas)."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def obtener_por_producto(self, producto_id: int, usuario_id: str) -> Optional[RecetaCultivo]:
        with self.engine.connect() as conexion:
            cabecera = conexion.execute(text("""
                SELECT id, usuario_id, producto_id, unidad_siembra, rendimiento_por_unidad,
                       dias_hasta_cosecha, notas, creado_en, actualizado_en
                FROM inventario.recetas_cultivo
                WHERE producto_id = :producto_id AND usuario_id = :usuario_id;
            """), {"producto_id": producto_id, "usuario_id": usuario_id}).fetchone()
            if not cabecera:
                return None

            lineas = conexion.execute(text(f"""
                SELECT ip.id, ip.receta_id, ip.insumo_id, ip.cantidad_por_unidad, ip.unidad,
                       ip.momento_aplicacion, ip.notas, {_COLUMNAS_INSUMO}
                FROM inventario.insumos_por_producto ip
                JOIN inventario.insumos i ON i.id = ip.insumo_id
                WHERE ip.receta_id = :receta_id
                ORDER BY ip.momento_aplicacion, i.nombre;
            """), {"receta_id": cabecera[0]}).fetchall()

        return RecetaCultivo(
            id=cabecera[0],
            usuario_id=str(cabecera[1]),
            producto_id=cabecera[2],
            unidad_siembra=cabecera[3],
            rendimiento_por_unidad=float(cabecera[4]) if cabecera[4] is not None else None,
            dias_hasta_cosecha=cabecera[5],
            notas=cabecera[6],
            creado_en=cabecera[7],
            actualizado_en=cabecera[8],
            insumos=[
                InsumoReceta(
                    id=f[0],
                    receta_id=f[1],
                    insumo_id=f[2],
                    cantidad_por_unidad=float(f[3]),
                    unidad=f[4],
                    momento_aplicacion=f[5],
                    notas=f[6],
                    insumo=a_insumo(f[7:]),
                )
                for f in lineas
            ],
        )

    def guardar(self, receta: RecetaCultivo) -> RecetaCultivo:
        """Crea o reemplaza la receta del producto completa, en una sola transacción."""
        with self.engine.begin() as conexion:
            receta_id = conexion.execute(text("""
                INSERT INTO inventario.recetas_cultivo
                    (usuario_id, producto_id, unidad_siembra, rendimiento_por_unidad, dias_hasta_cosecha, notas)
                VALUES (:usuario_id, :producto_id, :unidad_siembra, :rendimiento, :dias, :notas)
                ON CONFLICT (producto_id) DO UPDATE SET
                    unidad_siembra = EXCLUDED.unidad_siembra,
                    rendimiento_por_unidad = EXCLUDED.rendimiento_por_unidad,
                    dias_hasta_cosecha = EXCLUDED.dias_hasta_cosecha,
                    notas = EXCLUDED.notas,
                    actualizado_en = CURRENT_TIMESTAMP
                RETURNING id;
            """), {
                "usuario_id": receta.usuario_id,
                "producto_id": receta.producto_id,
                "unidad_siembra": receta.unidad_siembra,
                "rendimiento": receta.rendimiento_por_unidad,
                "dias": receta.dias_hasta_cosecha,
                "notas": receta.notas,
            }).scalar_one()

            conexion.execute(
                text("DELETE FROM inventario.insumos_por_producto WHERE receta_id = :id;"),
                {"id": receta_id},
            )
            for linea in receta.insumos:
                conexion.execute(text("""
                    INSERT INTO inventario.insumos_por_producto
                        (receta_id, insumo_id, cantidad_por_unidad, unidad, momento_aplicacion, notas)
                    VALUES (:receta_id, :insumo_id, :cantidad, :unidad, :momento, :notas);
                """), {
                    "receta_id": receta_id,
                    "insumo_id": linea.insumo_id,
                    "cantidad": linea.cantidad_por_unidad,
                    "unidad": linea.unidad,
                    "momento": linea.momento_aplicacion,
                    "notas": linea.notas,
                })

        return self.obtener_por_producto(receta.producto_id, receta.usuario_id)

    def eliminar_por_producto(self, producto_id: int, usuario_id: str) -> bool:
        query = text("""
            DELETE FROM inventario.recetas_cultivo
            WHERE producto_id = :producto_id AND usuario_id = :usuario_id;
        """)
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"producto_id": producto_id, "usuario_id": usuario_id}).rowcount > 0
