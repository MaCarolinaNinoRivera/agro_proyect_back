from typing import Optional

from src.core.logger import logger
from src.core.secretos import obtener_secreto
from src.core.settings import get_config
from src.ports.outbound.email_service_port import EmailServicePort

def crear_servicio_correo() -> Optional[EmailServicePort]:
    """
    El servicio que corresponde al entorno:
      - con NOTIFICACIONES_API_URL y el secreto NOTIFICATIONS_API_TOKEN → notifications-api;
      - en desarrollo, sin ellos → la consola (muestra el enlace en el registro, no envía nada);
      - en otro entorno sin ellos → None (la recuperación responde que el servicio no está disponible).
    """
    config = get_config()
    token = obtener_secreto("NOTIFICATIONS_API_TOKEN", obligatorio=False)
    if config.NOTIFICACIONES_API_URL and token:
        from src.adapters.outbound.email.notifications_api_email_service import NotificationsApiEmailService
        return NotificationsApiEmailService(config.NOTIFICACIONES_API_URL, token)
    if config.ENTORNO == "desarrollo":
        from src.adapters.outbound.email.console_email_service import ConsoleEmailService
        return ConsoleEmailService()
    logger.error("Correos: falta NOTIFICACIONES_API_URL o el secreto NOTIFICATIONS_API_TOKEN")
    return None
