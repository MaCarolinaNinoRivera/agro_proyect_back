from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text

from src.adapters.inbound.http.dependencies import (
    get_repository,
    obtener_usuario_id_actual,
    requerir_roles,
    verificar_token_activo,
)
from src.application.errors import DatosInvalidos, RecursoNoEncontrado, ServicioNoDisponible
from src.adapters.inbound.http.dtos.auth_dto import (
    ActivarCuentaRequest,
    ForgotPasswordRequest,
    LoginRequest,
    RegistroPublico,
    ResetPasswordRequest,
    UbicacionRequest,
    UsuarioCreate,
    UsuarioResponse,
    UsuarioUpdate,
)
from src.adapters.outbound.database.geo_repository import GeoRepository
from src.adapters.outbound.database.postgres_user_repository import PostgresUserRepository
from src.adapters.outbound.email import crear_servicio_correo
from src.application.auth_use_case import AuthUseCase
from src.application.manage_users_use_case import ManageUsersUseCase
from src.application.register_user_use_case import RegisterUserUseCase
from src.application.ubicacion_usuario_use_case import UbicacionUsuarioUseCase
from src.application.user_rules import ROL_USUARIO

router = APIRouter(prefix="/api/v1/auth", tags=["Seguridad - Usuarios y Roles"])

ROL_ADMIN = "ADMIN"
CAMPOS_SOLO_ADMIN = {"rol_id", "activo"}

def _usuario_a_respuesta(usuario, incluir_rol: bool = True) -> dict:
    datos = {
        "id": str(usuario.id),
        "nombre": usuario.nombre,
        "email": usuario.email,
        "ciudad_id": usuario.ciudad_id,
        "municipio_codigo": usuario.municipio_codigo,
        "activo": usuario.activo,
    }
    if incluir_rol:
        datos["rol_id"] = usuario.rol_id
    return datos

def _es_admin(token_info: dict) -> bool:
    return str(token_info.get("rol_nombre", "")).upper() == ROL_ADMIN

def _exigir_propio_o_admin(usuario_id: UUID, token_info: dict) -> None:
    """Un usuario solo puede ver o editar su propia cuenta, salvo el ADMIN."""
    if not _es_admin(token_info) and str(usuario_id) != str(token_info.get("sub")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Acceso denegado", "detalles": ["Solo puedes consultar o editar tu propia cuenta."]},
        )

@router.post("/registro", status_code=status.HTTP_201_CREATED)
def registrarse(
    datos: RegistroPublico,
    repo: PostgresUserRepository = Depends(get_repository),
):
    """
    Crea una cuenta de agricultor. El rol siempre es USUARIO (lo fija el servidor).
    Con municipio_codigo, la ciudad SIPSA se calcula sola (la más cercana al municipio).
    """
    usuario = RegisterUserUseCase(repo, GeoRepository(repo.engine)).ejecutar(
        nombre=datos.nombre,
        email=datos.email,
        password_raw=datos.password,
        rol_id=ROL_USUARIO,
        ciudad_id=datos.ciudad_id,
        municipio_codigo=datos.municipio_codigo,
    )
    return {"mensaje": "Cuenta creada exitosamente", "usuario": _usuario_a_respuesta(usuario, incluir_rol=False)}

@router.post("/login", status_code=status.HTTP_200_OK)
def login(
    credentials: LoginRequest,
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Inicia sesión y registra la sesión activa (una por usuario)."""
    return AuthUseCase(repo).iniciar_sesion(email=credentials.email, password=credentials.password)

@router.post("/forgot-password", status_code=status.HTTP_200_OK)
async def forgot_password(
    body: ForgotPasswordRequest,
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Envía el enlace de recuperación. Responde igual exista o no el correo."""
    use_case = AuthUseCase(user_repository=repo, email_service=crear_servicio_correo())
    return await use_case.solicitar_recuperacion(email=str(body.email))

@router.post("/reset-password", status_code=status.HTTP_200_OK)
async def reset_password(
    body: ResetPasswordRequest,
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Cambia la contraseña con el token recibido por correo."""
    return await AuthUseCase(repo).resetear_password(token=body.token, nueva_password=body.nueva_password)

@router.post("/activar-cuenta", status_code=status.HTTP_200_OK)
async def activar_cuenta(
    body: ActivarCuentaRequest,
    repo: PostgresUserRepository = Depends(get_repository),
):
    """El usuario creado por un administrador crea su contraseña con el enlace del correo."""
    return await AuthUseCase(repo).activar_cuenta(token=body.token, password=body.password)

@router.get("/me", status_code=status.HTTP_200_OK)
def obtener_mi_perfil(
    usuario_id: str = Depends(obtener_usuario_id_actual),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Perfil del usuario autenticado, con su rol, su ciudad y el municipio de su finca."""
    return ManageUsersUseCase(repo).obtener_mi_perfil(usuario_id)

@router.put("/me/ubicacion", status_code=status.HTTP_200_OK)
def confirmar_mi_ubicacion(
    body: UbicacionRequest,
    usuario_id: str = Depends(obtener_usuario_id_actual),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """
    El campesino confirma o cambia el municipio de su finca (y, opcionalmente, si es de clima
    frío, templado o caliente). Queda marcado como confirmado: la app no vuelve a preguntar.
    """
    return UbicacionUsuarioUseCase(repo, GeoRepository(repo.engine)).confirmar(
        usuario_id=usuario_id,
        municipio_codigo=body.municipio_codigo,
        clima_finca=body.clima_finca,
    )

@router.post("/logout", status_code=status.HTTP_200_OK)
def logout(
    token_info: dict = Depends(verificar_token_activo),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Cierra la sesión: el token deja de funcionar aunque no haya vencido."""
    with repo.engine.begin() as conexion:
        conexion.execute(
            text("DELETE FROM seguridad.sesiones_activas WHERE jti = :jti;"),
            {"jti": token_info["jti"]},
        )
    return {"mensaje": "Sesión cerrada y token anulado exitosamente"}

@router.post("/usuarios", status_code=status.HTTP_201_CREATED)
async def registrar_usuario(
    user_data: UsuarioCreate,
    repo: PostgresUserRepository = Depends(get_repository),
    _admin: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """
    Crea un usuario con cualquier rol. Solo ADMIN. Sin contraseña, la cuenta queda inactiva y al
    usuario le llega un correo para crear la suya (`invitacion_enviada` dice si salió).
    """
    usuario = RegisterUserUseCase(repo, GeoRepository(repo.engine)).ejecutar(
        nombre=user_data.nombre,
        email=user_data.email,
        password_raw=user_data.password,
        rol_id=user_data.rol_id,
        ciudad_id=user_data.ciudad_id,
        municipio_codigo=user_data.municipio_codigo,
    )
    if user_data.password:
        return {"mensaje": "Usuario registrado exitosamente", "usuario": _usuario_a_respuesta(usuario)}
    enviada = await AuthUseCase(repo, crear_servicio_correo()).invitar(str(usuario.id), usuario.email, usuario.nombre)
    return {
        "mensaje": ("Usuario creado. Le enviamos un correo para que cree su contraseña y active su cuenta." if enviada else
                    "Usuario creado, pero no se pudo enviar el correo de activación. Reenvíalo desde la lista de usuarios."),
        "invitacion_enviada": enviada,
        "usuario": _usuario_a_respuesta(usuario),
    }

@router.post("/usuarios/{usuario_id}/invitacion", status_code=status.HTTP_200_OK)
async def reenviar_invitacion(
    usuario_id: str,
    repo: PostgresUserRepository = Depends(get_repository),
    _admin: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Reenvía el correo de activación (el enlace anterior deja de servir). Solo ADMIN."""
    detalle = repo.obtener_usuario_con_detalles_por_id(usuario_id)
    if not detalle:
        raise RecursoNoEncontrado("El usuario no existe.")
    if detalle.get("activo"):
        raise DatosInvalidos("Esta cuenta ya está activa: si olvidó su contraseña, puede recuperarla desde el inicio de sesión.")
    enviada = await AuthUseCase(repo, crear_servicio_correo()).invitar(usuario_id, detalle["email"], detalle["nombre"])
    if not enviada:
        raise ServicioNoDisponible("No se pudo enviar el correo de activación. Intenta de nuevo en unos minutos.")
    return {"mensaje": f"Enviamos de nuevo el correo de activación a {detalle['email']}."}

@router.get("/usuarios", response_model=List[UsuarioResponse])
def obtener_usuarios(
    repo: PostgresUserRepository = Depends(get_repository),
    _admin: dict = Depends(requerir_roles([ROL_ADMIN])),
):
    """Lista todos los usuarios. Solo ADMIN."""
    return repo.listar_usuarios_con_detalles()

@router.get("/usuarios/{usuario_id}", response_model=UsuarioResponse)
def obtener_usuario_por_id(
    usuario_id: UUID,
    token_info: dict = Depends(verificar_token_activo),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """ADMIN consulta a cualquiera; los demás solo su propia cuenta."""
    _exigir_propio_o_admin(usuario_id, token_info)
    return ManageUsersUseCase(repo).obtener_usuario_por_id(str(usuario_id))

@router.put("/usuarios/{usuario_id}", status_code=status.HTTP_200_OK)
def actualizar_usuario(
    usuario_id: UUID,
    user_data: UsuarioUpdate,
    token_info: dict = Depends(verificar_token_activo),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """
    ADMIN edita a cualquiera. Los demás solo su propia cuenta (nombre y ciudad):
    no pueden cambiar su rol ni activarse/desactivarse.
    """
    _exigir_propio_o_admin(usuario_id, token_info)
    cambios = user_data.model_dump(exclude_unset=True)

    if not _es_admin(token_info):
        prohibidos = CAMPOS_SOLO_ADMIN & cambios.keys()
        if prohibidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "Acceso denegado",
                    "detalles": [f"No puedes cambiar: {', '.join(sorted(prohibidos))}."],
                },
            )

    if _es_admin(token_info) and str(usuario_id) == str(token_info.get("sub")):
        if cambios.get("activo") is False or ("rol_id" in cambios and cambios["rol_id"] != 1):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "Operación no permitida", "detalles": ["No puedes quitarte el rol de administrador ni desactivar tu propia cuenta."]},
            )

    return ManageUsersUseCase(repo).actualizar_usuario(usuario_id=str(usuario_id), **cambios)

@router.delete("/usuarios/{usuario_id}", status_code=status.HTTP_200_OK)
def eliminar_usuario(
    usuario_id: UUID,
    token_info: dict = Depends(requerir_roles([ROL_ADMIN])),
    repo: PostgresUserRepository = Depends(get_repository),
):
    """Elimina un usuario. Solo ADMIN, y nunca a sí mismo."""
    if str(usuario_id) == str(token_info.get("sub")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Operación no permitida", "detalles": ["No puedes eliminar tu propia cuenta."]},
        )
    return ManageUsersUseCase(repo).eliminar_usuario(str(usuario_id))
