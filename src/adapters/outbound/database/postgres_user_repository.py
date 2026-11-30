from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.geo_entities import nombre_para_mostrar
from src.domain.security_entities import Usuario

_COLUMNAS_USUARIO = (
    "id, nombre, email, password_hash, rol_id, ciudad_id, activo, creado_en, "
    "municipio_codigo, clima_finca, municipio_confirmado_en"
)
_COLUMNAS_EDITABLES = {
    "nombre", "email", "password_hash", "rol_id", "ciudad_id", "activo",
    "municipio_codigo", "clima_finca", "municipio_confirmado_en",
}

_SQL_DETALLE = """
    SELECT
        u.id, u.nombre, u.email, u.rol_id, r.nombre AS rol_nombre,
        u.ciudad_id, CONCAT(c.municipio, ' - ', c.departamento) AS ciudad_nombre,
        u.activo, u.creado_en,
        u.municipio_codigo, m.municipio AS municipio_dane, m.departamento AS departamento_dane,
        u.clima_finca, u.municipio_confirmado_en
    FROM seguridad.usuarios u
    LEFT JOIN seguridad.roles r ON u.rol_id = r.id
    LEFT JOIN analitica.ciudades_sipsa c ON u.ciudad_id = c.id
    LEFT JOIN geo.municipios m ON m.codigo_divipola = u.municipio_codigo
"""

def _nombre_municipio(municipio_dane: Optional[str], departamento_dane: Optional[str]) -> Optional[str]:
    """'TUNJA' + 'BOYACÁ' → 'Tunja, Boyacá'. Bogotá no se repite: 'Bogotá, D.C.'."""
    if not municipio_dane:
        return None
    municipio = nombre_para_mostrar(municipio_dane)
    departamento = nombre_para_mostrar(departamento_dane or "")
    return municipio if not departamento or municipio == departamento else f"{municipio}, {departamento}"

def _a_usuario(fila) -> Usuario:
    return Usuario(
        id=str(fila[0]),
        nombre=fila[1],
        email=fila[2],
        password_hash=fila[3],
        rol_id=fila[4],
        ciudad_id=fila[5],
        activo=fila[6],
        creado_en=fila[7],
        municipio_codigo=fila[8],
        clima_finca=fila[9],
        municipio_confirmado_en=fila[10],
    )

def _a_dict_detalle(fila) -> Dict[str, Any]:
    return {
        "id": str(fila[0]),
        "nombre": fila[1],
        "email": fila[2],
        "rol_id": fila[3],
        "rol_nombre": fila[4],
        "ciudad_id": fila[5],
        "ciudad_nombre": fila[6],
        "activo": fila[7],
        "creado_en": fila[8],
        "municipio_codigo": fila[9],
        "municipio_nombre": _nombre_municipio(fila[10], fila[11]),
        "clima_finca": fila[12],
        "municipio_confirmado_en": fila[13],
    }

class PostgresUserRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_usuario(self, usuario: Usuario) -> Usuario:
        query = text("""
            INSERT INTO seguridad.usuarios (
                nombre, email, password_hash, rol_id, ciudad_id, activo,
                municipio_codigo, clima_finca, municipio_confirmado_en
            )
            VALUES (
                :nombre, :email, :password_hash, :rol_id, :ciudad_id, :activo,
                :municipio_codigo, :clima_finca, :municipio_confirmado_en
            )
            RETURNING id, creado_en;
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {
                "nombre": usuario.nombre,
                "email": usuario.email,
                "password_hash": usuario.password_hash,
                "rol_id": usuario.rol_id,
                "ciudad_id": usuario.ciudad_id,
                "activo": usuario.activo,
                "municipio_codigo": usuario.municipio_codigo,
                "clima_finca": usuario.clima_finca,
                "municipio_confirmado_en": usuario.municipio_confirmado_en,
            }).fetchone()
        if fila:
            usuario.id = str(fila[0])
            usuario.creado_en = fila[1]
        return usuario

    def obtener_usuario_por_email(self, email: str) -> Optional[Usuario]:
        query = text(f"SELECT {_COLUMNAS_USUARIO} FROM seguridad.usuarios WHERE email = :email;")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"email": email}).fetchone()
        return _a_usuario(fila) if fila else None

    def obtener_usuario_por_id(self, usuario_id: str) -> Optional[Usuario]:
        query = text(f"SELECT {_COLUMNAS_USUARIO} FROM seguridad.usuarios WHERE id = :usuario_id;")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"usuario_id": usuario_id}).fetchone()
        return _a_usuario(fila) if fila else None

    def listar_usuarios(self) -> List[Usuario]:
        query = text(f"SELECT {_COLUMNAS_USUARIO} FROM seguridad.usuarios;")
        with self.engine.connect() as conexion:
            return [_a_usuario(f) for f in conexion.execute(query)]

    def actualizar_usuario(self, usuario_id: str, datos: Dict[str, Any]) -> Optional[Usuario]:
        """Actualiza solo los campos enviados (y permitidos)."""
        if not datos:
            return self.obtener_usuario_por_id(usuario_id)

        no_permitidos = set(datos) - _COLUMNAS_EDITABLES
        if no_permitidos:
            raise ValueError(f"Campos no permitidos para actualizar: {sorted(no_permitidos)}")

        sets = ", ".join(f"{columna} = :{columna}" for columna in datos)
        query = text(f"""
            UPDATE seguridad.usuarios
            SET {sets}
            WHERE id = :usuario_id
            RETURNING {_COLUMNAS_USUARIO};
        """)
        with self.engine.begin() as conexion:
            fila = conexion.execute(query, {**datos, "usuario_id": usuario_id}).fetchone()
            if fila and datos.get("activo") is False:
                conexion.execute(text("UPDATE seguridad.tokens_recuperacion SET usado = TRUE "
                                      "WHERE usuario_id = :u AND usado = FALSE;"), {"u": usuario_id})
                conexion.execute(text("DELETE FROM seguridad.sesiones_activas WHERE usuario_id = :u;"), {"u": usuario_id})
        return _a_usuario(fila) if fila else None

    def eliminar_usuario(self, usuario_id: str) -> bool:
        query = text("DELETE FROM seguridad.usuarios WHERE id = :usuario_id;")
        with self.engine.begin() as conexion:
            return conexion.execute(query, {"usuario_id": usuario_id}).rowcount > 0

    def listar_usuarios_con_detalles(self) -> List[Dict[str, Any]]:
        """Usuarios con el nombre del rol, de la ciudad y del municipio."""
        with self.engine.connect() as conexion:
            return [_a_dict_detalle(f) for f in conexion.execute(text(_SQL_DETALLE + ";"))]

    def obtener_usuario_con_detalles_por_id(self, usuario_id: str) -> Optional[Dict[str, Any]]:
        query = text(_SQL_DETALLE + " WHERE u.id = :usuario_id;")
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"usuario_id": usuario_id}).fetchone()
        return _a_dict_detalle(fila) if fila else None

    def existe_ciudad(self, ciudad_id: int) -> bool:
        query = text("SELECT 1 FROM analitica.ciudades_sipsa WHERE id = :ciudad_id AND activo = TRUE;")
        with self.engine.connect() as conexion:
            return conexion.execute(query, {"ciudad_id": ciudad_id}).fetchone() is not None

    def registrar_sesion(self, usuario_id: str, jti: str, token_expiracion) -> None:
        """Reemplaza la sesión activa del usuario por la nueva (en una sola transacción)."""
        with self.engine.begin() as conexion:
            conexion.execute(
                text("DELETE FROM seguridad.sesiones_activas WHERE usuario_id = :usuario_id;"),
                {"usuario_id": usuario_id},
            )
            conexion.execute(
                text("""
                    INSERT INTO seguridad.sesiones_activas (usuario_id, jti, token_expiracion)
                    VALUES (:usuario_id, :jti, :token_expiracion);
                """),
                {"usuario_id": usuario_id, "jti": jti, "token_expiracion": token_expiracion},
            )

    async def buscar_por_email(self, email: str) -> dict | None:
        query = text("""
            SELECT id, nombre, email, activo
            FROM seguridad.usuarios
            WHERE LOWER(email) = LOWER(:email)
            LIMIT 1;
        """)
        with self.engine.connect() as conexion:
            fila = conexion.execute(query, {"email": email}).mappings().first()
        return dict(fila) if fila else None

    async def guardar_token_recuperacion(
        self, usuario_id: str, token_hash: str, expiracion: datetime, tipo: str = "RECUPERACION"
    ) -> None:
        """Guarda el token nuevo y anula los pendientes del mismo tipo: solo sirve el último enlace."""
        with self.engine.begin() as conexion:
            conexion.execute(
                text("UPDATE seguridad.tokens_recuperacion SET usado = TRUE "
                     "WHERE usuario_id = :usuario_id AND tipo = :tipo AND usado = FALSE;"),
                {"usuario_id": usuario_id, "tipo": tipo},
            )
            conexion.execute(text("""
                INSERT INTO seguridad.tokens_recuperacion (usuario_id, token_hash, expiracion, usado, tipo)
                VALUES (:usuario_id, :token_hash, :expiracion, FALSE, :tipo);
            """), {"usuario_id": usuario_id, "token_hash": token_hash, "expiracion": expiracion, "tipo": tipo})

    async def verificar_y_consumir_token(self, token_hash: str, tipo: str = "RECUPERACION") -> str | None:
        """Busca un token válido DE ESE TIPO y lo marca como usado (en la misma transacción)."""
        with self.engine.begin() as conexion:
            token = conexion.execute(
                text("""
                    SELECT id, usuario_id
                    FROM seguridad.tokens_recuperacion
                    WHERE token_hash = :token_hash AND tipo = :tipo AND usado = FALSE AND expiracion > NOW()
                    ORDER BY creado_en DESC
                    LIMIT 1
                    FOR UPDATE;
                """),
                {"token_hash": token_hash, "tipo": tipo},
            ).mappings().first()

            if not token:
                return None

            conexion.execute(
                text("UPDATE seguridad.tokens_recuperacion SET usado = TRUE WHERE id = :token_id;"),
                {"token_id": token["id"]},
            )
            return str(token["usuario_id"])

    async def cerrar_sesiones_y_enlaces(self, usuario_id: str) -> None:
        """Tras cambiar la contraseña: fuera las sesiones abiertas y los demás enlaces pendientes."""
        with self.engine.begin() as conexion:
            conexion.execute(text("DELETE FROM seguridad.sesiones_activas WHERE usuario_id = :u;"), {"u": usuario_id})
            conexion.execute(text("UPDATE seguridad.tokens_recuperacion SET usado = TRUE "
                                  "WHERE usuario_id = :u AND usado = FALSE;"), {"u": usuario_id})

    async def activar_con_password(self, usuario_id: str, password_hash: str) -> bool:
        """La cuenta nueva queda con la contraseña que eligió el usuario, y activa."""
        with self.engine.begin() as conexion:
            return conexion.execute(
                text("UPDATE seguridad.usuarios SET password_hash = :h, activo = TRUE WHERE id = :u;"),
                {"h": password_hash, "u": usuario_id},
            ).rowcount > 0

    async def actualizar_password(self, usuario_id: str, nuevo_password_hash: str) -> bool:
        query = text("""
            UPDATE seguridad.usuarios
            SET password_hash = :password_hash
            WHERE id = :usuario_id;
        """)
        with self.engine.begin() as conexion:
            resultado = conexion.execute(query, {
                "usuario_id": usuario_id,
                "password_hash": nuevo_password_hash,
            })
        return resultado.rowcount > 0
