import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from src.application.errors import NoAutorizado, OperacionFallida, ServicioNoDisponible
from src.core.logger import logger
from src.core.security import crear_token_acceso, obtener_password_hash, verificar_password
from src.core.settings import get_config
from src.domain.security_entities import Password
from src.ports.outbound.user_repository_port import UserRepositoryPort

# Respaldo si el usuario no trae el nombre del rol desde la base
_ROLES_POR_ID = {1: "ADMIN", 2: "ASESOR", 3: "USUARIO"}

# Mismo mensaje en todos los casos: no revela si el correo existe
_CREDENCIALES_INVALIDAS = "Correo o contraseña incorrectos."


def generar_hash_token_recuperacion(token: str) -> str:
    """Hash determinista para guardar y buscar tokens sin guardar el token plano."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthUseCase:
    def __init__(self, user_repository: UserRepositoryPort, email_service=None):
        self.user_repository = user_repository
        self.email_service = email_service

    def iniciar_sesion(self, email: str, password: str):
        usuario = self.user_repository.obtener_usuario_por_email(email.strip().lower())

        # Primero la contraseña: así un tercero no puede saber qué cuentas
        # existen o están inactivas probando correos
        if not usuario or not verificar_password(password, usuario.password_hash):
            raise NoAutorizado(_CREDENCIALES_INVALIDAS)

        if not usuario.activo:
            raise NoAutorizado("Tu cuenta está inactiva. Contacta al administrador.")

        nombre_rol = self._nombre_rol(usuario)
        jti = str(uuid.uuid4())

        access_token, token_expiracion = crear_token_acceso(
            data={
                "sub": str(usuario.id),
                "email": usuario.email,
                "rol_nombre": nombre_rol,
                "jti": jti,
            }
        )

        self.user_repository.registrar_sesion(
            usuario_id=str(usuario.id),
            jti=jti,
            token_expiracion=token_expiracion,
        )

        return {
            "access_token": access_token,
            "token_type": "bearer",
            "jti": jti,
            "usuario": {
                "id": str(usuario.id),
                "nombre": usuario.nombre,
                "email": usuario.email,
                "rol_id": usuario.rol_id,
                "rol_nombre": nombre_rol,
            },
        }

    def _nombre_rol(self, usuario) -> str:
        """Nombre del rol desde seguridad.roles; si no se puede, usa el mapa local."""
        try:
            detalle = self.user_repository.obtener_usuario_con_detalles_por_id(str(usuario.id))
            if detalle and detalle.get("rol_nombre"):
                return str(detalle["rol_nombre"]).upper()
        except Exception:
            pass
        return _ROLES_POR_ID.get(usuario.rol_id, "USUARIO")

    async def solicitar_recuperacion(self, email: str) -> dict[str, str]:
        """
        'Olvidé mi contraseña'. Responde SIEMPRE lo mismo, exista o no el correo y se envíe o no:
        así nadie puede averiguar qué correos tienen cuenta. Un fallo del envío queda en el registro.
        """
        respuesta = {"mensaje": "Si el correo está registrado, se ha enviado un enlace de recuperación."}
        if self.email_service is None:
            raise ServicioNoDisponible("El servicio de correo no está configurado.")

        usuario = await self.user_repository.buscar_por_email(email.strip().lower())
        # A una cuenta inactiva (desactivada, o sin activar todavía) no se le envía recuperación
        if not usuario or not usuario.get("activo"):
            return respuesta

        minutos = get_config().MINUTOS_VIGENCIA_RECUPERACION
        token = secrets.token_urlsafe(32)
        await self.user_repository.guardar_token_recuperacion(
            usuario_id=str(usuario["id"]), token_hash=generar_hash_token_recuperacion(token),
            expiracion=datetime.now(timezone.utc) + timedelta(minutes=minutos), tipo="RECUPERACION",
        )
        try:
            await self.email_service.enviar_recuperacion(usuario["email"], usuario.get("nombre") or "", token)
        except Exception as error:
            logger.error("No se pudo enviar el correo de recuperación: %s", error)
        return respuesta

    async def resetear_password(self, token: str, nueva_password: str) -> dict[str, str]:
        # Primero la contraseña (las mismas reglas que el registro): si no cumple, el enlace no se gasta
        clave = str(Password(nueva_password))
        usuario_id = await self.user_repository.verificar_y_consumir_token(
            generar_hash_token_recuperacion(token), tipo="RECUPERACION"
        )
        if not usuario_id:
            raise NoAutorizado("El enlace de recuperación no es válido o ya expiró. Pide uno nuevo.")

        actualizado = await self.user_repository.actualizar_password(
            usuario_id=usuario_id, nuevo_password_hash=obtener_password_hash(clave),
        )
        if not actualizado:
            raise OperacionFallida("No fue posible actualizar la contraseña.")
        # Si alguien tenía la sesión abierta (o un enlace viejo), deja de servirle
        await self.user_repository.cerrar_sesiones_y_enlaces(usuario_id)
        return {"mensaje": "Contraseña actualizada. Ya puedes iniciar sesión con la nueva."}

    # ------------------------------------------------------------------ #
    # Cuentas creadas por un administrador
    # ------------------------------------------------------------------ #
    async def invitar(self, usuario_id: str, email: str, nombre: str) -> bool:
        """
        Envía el enlace para crear la contraseña y activar la cuenta (anula los anteriores).
        Devuelve si el correo salió: lo usa solo el administrador, no hay nada que ocultar.
        """
        if self.email_service is None:
            logger.error("Invitación sin enviar: el servicio de correo no está configurado")
            return False
        horas = get_config().HORAS_VIGENCIA_ACTIVACION
        token = secrets.token_urlsafe(32)
        await self.user_repository.guardar_token_recuperacion(
            usuario_id=str(usuario_id), token_hash=generar_hash_token_recuperacion(token),
            expiracion=datetime.now(timezone.utc) + timedelta(hours=horas), tipo="ACTIVACION",
        )
        try:
            await self.email_service.enviar_activacion(email, nombre, token)
            return True
        except Exception as error:
            logger.error("No se pudo enviar el correo de activación: %s", error)
            return False

    async def activar_cuenta(self, token: str, password: str) -> dict[str, str]:
        """El usuario nuevo crea su contraseña con el enlace del correo, y su cuenta queda activa."""
        # Primero la contraseña (las mismas reglas que el registro): si no cumple, el enlace no se gasta
        clave = str(Password(password))
        usuario_id = await self.user_repository.verificar_y_consumir_token(
            generar_hash_token_recuperacion(token), tipo="ACTIVACION"
        )
        if not usuario_id:
            raise NoAutorizado("El enlace de activación no es válido o ya expiró. Pide al administrador uno nuevo.")
        if not await self.user_repository.activar_con_password(usuario_id, obtener_password_hash(clave)):
            raise OperacionFallida("No fue posible activar la cuenta.")
        return {"mensaje": "¡Tu cuenta está activa! Ya puedes iniciar sesión."}
