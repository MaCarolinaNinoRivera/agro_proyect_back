from typing import List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.costos_entities import Insumo
from src.ports.outbound.costos_repository_ports import InsumoRepositoryPort

_COLUMNAS = (
    "id, usuario_id, nombre, categoria, unidad_medida, contenido_por_unidad, unidad_contenido, "
    "ultimo_precio_unitario, descripcion, activo, creado_en, actualizado_en"
)

def a_insumo(fila) -> Insumo:
    return Insumo(
        id=fila[0],
        usuario_id=str(fila[1]),
        nombre=fila[2],
        categoria=fila[3],
        unidad_medida=fila[4],
        contenido_por_unidad=float(fila[5]) if fila[5] is not None else None,
        unidad_contenido=fila[6],
        ultimo_precio_unitario=float(fila[7]) if fila[7] is not None else None,
        descripcion=fila[8],
        activo=fila[9],
        creado_en=fila[10],
        actualizado_en=fila[11],
    )

def _params(insumo: Insumo) -> dict:
    return {
        "usuario_id": insumo.usuario_id,
        "nombre": insumo.nombre,
        "categoria": insumo.categoria,
        "unidad_medida": insumo.unidad_medida,
        "contenido_por_unidad": insumo.contenido_por_unidad,
        "unidad_contenido": insumo.unidad_contenido,
        "ultimo_precio_unitario": insumo.ultimo_precio_unitario,
        "descripcion": insumo.descripcion,
    }

class PostgresInsumoRepository(InsumoRepositoryPort):
    """Tabla inventario.insumos."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar(self, insumo: Insumo) -> Insumo:
        query = text(f"""
            INSERT INTO inventario.insumos
                (usuario_id, nombre, categoria, unidad_medida, contenido_por_unidad,
                 unidad_contenido, ultimo_precio_unitario, descripcion)
            VALUES (:usuario_id, :nombre, :categoria, :unidad_medida, :contenido_por_unidad,
                    :unidad_contenido, :ultimo_precio_unitario, :descripcion)
            RETURNING {_COLUMNAS};
        """)
        with self.engine.begin() as conexion:
            return a_insumo(conexion.execute(query, _params(insumo)).fetchone())

    def listar(self, usuario_id: str, incluir_inactivos: bool = False) -> List[Insumo]:
        filtro = "" if incluir_inactivos else " AND activo"
        query = text(f"""
            SELECT {_COLUMNAS} FROM inventario.insumos
            WHERE usuario_id = :usuario_id{filtro}
            ORDER BY nombre;
        """)
        with self.engine.connect() as conexion:
            return [a_insumo(f) for f in conexion.execute(query, {"usuario_id": usuario_id})]

    def obtener(self, insumo_id: int, usuario_id: Optional[str] = None) -> Optional[Insumo]:
        filtro = " AND usuario_id = :usuario_id" if usuario_id else ""
        query = text(f"SELECT {_COLUMNAS} FROM inventario.insumos WHERE id = :id{filtro};")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"id": insumo_id, "usuario_id": usuario_id}).fetchone()
        return a_insumo(fila) if fila else None

    def obtener_por_nombre(self, nombre: str, usuario_id: str) -> Optional[Insumo]:
        query = text(f"""
            SELECT {_COLUMNAS} FROM inventario.insumos
            WHERE usuario_id = :usuario_id AND LOWER(nombre) = LOWER(:nombre);
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"usuario_id": usuario_id, "nombre": nombre.strip()}).fetchone()
        return a_insumo(fila) if fila else None

    def actualizar(self, insumo: Insumo) -> Optional[Insumo]:
        query = text(f"""
            UPDATE inventario.insumos
            SET nombre = :nombre, categoria = :categoria, unidad_medida = :unidad_medida,
                contenido_por_unidad = :contenido_por_unidad, unidad_contenido = :unidad_contenido,
                ultimo_precio_unitario = :ultimo_precio_unitario, descripcion = :descripcion,
                activo = :activo, actualizado_en = CURRENT_TIMESTAMP
            WHERE id = :id AND usuario_id = :usuario_id
            RETURNING {_COLUMNAS};
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(
                query, {**_params(insumo), "id": insumo.id, "activo": insumo.activo}
            ).fetchone()
        return a_insumo(fila) if fila else None

    def desactivar(self, insumo_id: int, usuario_id: str) -> bool:
        """Se desactiva en vez de borrar: conserva los gastos y recetas que lo usan."""
        query = text("""
            UPDATE inventario.insumos SET activo = FALSE, actualizado_en = CURRENT_TIMESTAMP
            WHERE id = :id AND usuario_id = :usuario_id;
        """)
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"id": insumo_id, "usuario_id": usuario_id}).rowcount > 0
