from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.inventory_entities import Producto
from src.ports.outbound.product_repository_port import ProductRepositoryPort

_COLUMNAS = "id, nombre, categoria, unidad_medida, descripcion, usuario_id, peso_promedio_kg"

def _a_producto(fila) -> Producto:
    return Producto(
        id=fila[0],
        nombre=fila[1],
        categoria=fila[2],
        unidad_medida=fila[3],
        descripcion=fila[4],
        usuario_id=str(fila[5]) if fila[5] else None,
        peso_promedio_kg=float(fila[6]) if fila[6] is not None else None,
    )

def _filtro_dueno(usuario_id: Optional[str]) -> tuple[str, dict]:
    """Condición SQL para limitar a los productos del usuario (vacía si es None)."""
    if not usuario_id:
        return "", {}
    return " AND usuario_id = :usuario_id", {"usuario_id": usuario_id}

class PostgresProductRepository(ProductRepositoryPort):
    """Tabla inventario.productos (cada producto pertenece a un usuario)."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_producto(self, producto: Producto) -> Producto:
        query = text("""
            INSERT INTO inventario.productos
                (usuario_id, nombre, categoria, unidad_medida, descripcion, peso_promedio_kg)
            VALUES (:usuario_id, :nombre, :categoria, :unidad_medida, :descripcion, :peso_promedio_kg)
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "usuario_id": producto.usuario_id,
                "nombre": producto.nombre,
                "categoria": producto.categoria,
                "unidad_medida": producto.unidad_medida,
                "descripcion": producto.descripcion,
                "peso_promedio_kg": producto.peso_promedio_kg,
            }).fetchone()
        if fila:
            producto.id = fila[0]
        return producto

    def obtener_todos_los_productos(self, usuario_id: Optional[str] = None) -> List[Producto]:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"SELECT {_COLUMNAS} FROM inventario.productos WHERE TRUE{filtro} ORDER BY nombre;")
        with self.engine.connect() as conexion:
            return [_a_producto(f) for f in conexion.execute(query, params)]

    def obtener_producto_por_id(self, producto_id: int, usuario_id: Optional[str] = None) -> Optional[Producto]:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"SELECT {_COLUMNAS} FROM inventario.productos WHERE id = :id{filtro};")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": producto_id, **params}).fetchone()
        return _a_producto(fila) if fila else None

    def obtener_producto_por_nombre(self, nombre: str, usuario_id: Optional[str] = None) -> Optional[Producto]:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"""
            SELECT {_COLUMNAS} FROM inventario.productos
            WHERE LOWER(nombre) = LOWER(:nombre){filtro};
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"nombre": nombre.strip(), **params}).fetchone()
        return _a_producto(fila) if fila else None

    def actualizar_producto(self, producto: Producto) -> Optional[Producto]:
        filtro, params = _filtro_dueno(producto.usuario_id)
        query = text(f"""
            UPDATE inventario.productos
            SET nombre = :nombre, categoria = :categoria,
                unidad_medida = :unidad_medida, descripcion = :descripcion,
                peso_promedio_kg = :peso_promedio_kg
            WHERE id = :id{filtro}
            RETURNING id;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "id": producto.id,
                "nombre": producto.nombre,
                "categoria": producto.categoria,
                "unidad_medida": producto.unidad_medida,
                "descripcion": producto.descripcion,
                "peso_promedio_kg": producto.peso_promedio_kg,
                **params,
            }).fetchone()
        return producto if fila else None

    def fusionar_productos(self, origen_id: int, destino_id: int, usuario_id: str) -> dict:
        """
        Corrige un producto mal identificado: todo lo del origen pasa al destino
        (inventario, movimientos vigentes y archivados, gastos, siembras y receta).
        Una sola transacción: si algo falla, no cambia nada.
        """
        ids = {"origen": origen_id, "destino": destino_id, "usuario_id": usuario_id}
        with self.engine.begin() as conexion:
            nombres = dict(conexion.execute(text("""
                SELECT id, nombre FROM inventario.productos
                WHERE id IN (:origen, :destino) AND usuario_id = :usuario_id
                FOR UPDATE;
            """), ids).fetchall())
            if origen_id not in nombres or destino_id not in nombres:
                return {}

            lotes = conexion.execute(text("""
                INSERT INTO inventario.inventario_actual
                    (producto_id, lote_id, cantidad_actual, umbral_minimo, cantidad_de_foto)
                SELECT :destino, lote_id, cantidad_actual, umbral_minimo, cantidad_de_foto
                FROM inventario.inventario_actual WHERE producto_id = :origen
                ON CONFLICT (producto_id, lote_id) DO UPDATE SET
                    cantidad_actual = inventario_actual.cantidad_actual + EXCLUDED.cantidad_actual,
                    umbral_minimo = GREATEST(inventario_actual.umbral_minimo, EXCLUDED.umbral_minimo),
                    actualizado_en = CURRENT_TIMESTAMP
                RETURNING lote_id;
            """), ids).rowcount
            conexion.execute(text("DELETE FROM inventario.inventario_actual WHERE producto_id = :origen;"), ids)

            movimientos = conexion.execute(text("""
                UPDATE inventario.movimientos_inventario
                SET producto_id = :destino,
                    detalles = COALESCE(detalles, '{}'::jsonb)
                               || jsonb_build_object('corregido_desde_producto', CAST(:nombre_origen AS text))
                WHERE producto_id = :origen;
            """), {**ids, "nombre_origen": nombres[origen_id]}).rowcount
            conexion.execute(text(
                "UPDATE inventario.movimientos_inventario_historico SET producto_id = :destino WHERE producto_id = :origen;"
            ), ids)

            gastos = conexion.execute(text(
                "UPDATE inventario.gastos SET producto_id = :destino WHERE producto_id = :origen;"
            ), ids).rowcount

            siembras = conexion.execute(text("""
                UPDATE inventario.siembras SET producto_id = :destino, actualizado_en = CURRENT_TIMESTAMP
                WHERE producto_id = :origen AND usuario_id = :usuario_id;
            """), ids).rowcount

            receta = conexion.execute(text("""
                UPDATE inventario.recetas_cultivo SET producto_id = :destino, actualizado_en = CURRENT_TIMESTAMP
                WHERE producto_id = :origen
                  AND NOT EXISTS (SELECT 1 FROM inventario.recetas_cultivo WHERE producto_id = :destino);
            """), ids).rowcount

            conexion.execute(text(
                "DELETE FROM inventario.productos WHERE id = :origen AND usuario_id = :usuario_id;"
            ), ids)

        return {
            "origen": nombres[origen_id],
            "destino": nombres[destino_id],
            "lotes": lotes,
            "movimientos": movimientos,
            "gastos": gastos,
            "siembras": siembras,
            "receta_movida": receta > 0,
        }

    def eliminar_inventado_por_foto(self, producto_id: int, historial_id: int, usuario_id: str) -> bool:
        """
        Borra un producto que la foto creó por error y el campesino desmintió en ese mismo análisis:
        el producto, su inventario y los movimientos que generó ESE análisis.

        Solo si no tiene nada más: ni movimientos de otros análisis o del campesino, ni gastos,
        ni siembras, ni receta. Si tiene algo, devuelve False y no toca nada (es un producto real).
        La huella queda en el historial del análisis (lo que dijo la IA y lo que corrigió el campesino).
        """
        params = {"id": producto_id, "h": str(historial_id), "usuario_id": usuario_id}
        with self.engine.begin() as conexion:
            existe = conexion.execute(text("""
                SELECT 1 FROM inventario.productos WHERE id = :id AND usuario_id = :usuario_id FOR UPDATE;
            """), params).fetchone()
            if not existe:
                return False
            otras_referencias = conexion.execute(text("""
                SELECT
                    EXISTS (SELECT 1 FROM inventario.movimientos_inventario m
                            WHERE m.producto_id = :id
                              AND COALESCE(m.detalles->>'historial_deteccion_id', '') <> :h)
                 OR EXISTS (SELECT 1 FROM inventario.movimientos_inventario_historico mh WHERE mh.producto_id = :id)
                 OR EXISTS (SELECT 1 FROM inventario.gastos g WHERE g.producto_id = :id)
                 OR EXISTS (SELECT 1 FROM inventario.siembras s WHERE s.producto_id = :id)
                 OR EXISTS (SELECT 1 FROM inventario.recetas_cultivo r WHERE r.producto_id = :id);
            """), params).scalar()
            if otras_referencias:
                return False
            conexion.execute(text("""
                DELETE FROM inventario.movimientos_inventario
                WHERE producto_id = :id AND detalles->>'historial_deteccion_id' = :h;
            """), params)
            conexion.execute(text("DELETE FROM inventario.inventario_actual WHERE producto_id = :id;"), params)
            conexion.execute(text(
                "DELETE FROM inventario.productos WHERE id = :id AND usuario_id = :usuario_id;"
            ), params)
        return True

    def eliminar_producto(self, producto_id: int, usuario_id: Optional[str] = None) -> bool:
        filtro, params = _filtro_dueno(usuario_id)
        query = text(f"DELETE FROM inventario.productos WHERE id = :id{filtro};")
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"id": producto_id, **params}).rowcount > 0
