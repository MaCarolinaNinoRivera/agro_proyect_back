import secrets
from datetime import datetime, timezone
from typing import Optional

from src.application.errors import Conflicto, DatosInvalidos
from src.application.user_rules import validar_ciudad, validar_rol
from src.core.security import obtener_password_hash
from src.domain.security_entities import Password, Usuario
from src.ports.outbound.geo_repository_port import GeoRepositoryPort
from src.ports.outbound.user_repository_port import UserRepositoryPort

class RegisterUserUseCase:
    def __init__(self, user_repository: UserRepositoryPort, geo_repository: Optional[GeoRepositoryPort] = None):
        self.user_repository = user_repository
        self.geo_repository = geo_repository

    def ejecutar(
        self,
        nombre: str,
        email: str,
        password_raw: Optional[str],
        rol_id: int,
        ciudad_id: Optional[int] = None,
        municipio_codigo: Optional[str] = None,
    ) -> Usuario:
        """
        Con contraseña: la cuenta queda activa (registro público, o un administrador que la define).
        Sin contraseña (la crea un administrador): queda INACTIVA, con una contraseña aleatoria que
        nadie conoce, hasta que el usuario cree la suya con el enlace de activación del correo.

        Si llega el municipio de la finca, la ciudad SIPSA se calcula sola (la más cercana) y el
        municipio queda confirmado: el campesino lo eligió él mismo, no hay que volver a preguntarle.
        """
        invitado = not password_raw
        secure_password = None if invitado else Password(password_raw)

        validar_rol(rol_id)

        municipio_confirmado_en = None
        if municipio_codigo:
            if self.geo_repository is None:
                raise RuntimeError("RegisterUserUseCase necesita geo_repository para registrar el municipio.")
            municipio = self.geo_repository.obtener_municipio(municipio_codigo)
            if municipio is None:
                raise DatosInvalidos("El municipio elegido no existe.")
            if municipio.ciudad_sipsa_cercana_id is not None:
                ciudad_id = municipio.ciudad_sipsa_cercana_id
            municipio_confirmado_en = None if invitado else datetime.now(timezone.utc)

        validar_ciudad(self.user_repository, ciudad_id)

        email_normalizado = email.strip().lower()
        if self.user_repository.obtener_usuario_por_email(email_normalizado):
            raise Conflicto("El correo electrónico ya se encuentra registrado en el sistema.")

        nuevo_usuario = Usuario(
            nombre=nombre.strip(),
            email=email_normalizado,
            password_hash=obtener_password_hash(secrets.token_urlsafe(32) if invitado else str(secure_password)),
            rol_id=rol_id,
            ciudad_id=ciudad_id,
            activo=not invitado,
            municipio_codigo=municipio_codigo,
            municipio_confirmado_en=municipio_confirmado_en,
        )
        return self.user_repository.guardar_usuario(nuevo_usuario)
