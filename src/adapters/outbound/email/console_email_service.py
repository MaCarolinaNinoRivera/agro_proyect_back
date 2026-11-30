from src.core.logger import logger
from src.core.settings import get_config
from src.ports.outbound.email_service_port import EmailServicePort

RUTA_RECUPERACION = "/restablecer-clave?token="
RUTA_ACTIVACION = "/activar-cuenta?token="

class ConsoleEmailService(EmailServicePort):
    async def enviar_recuperacion(self, destinatario: str, nombre: str, token: str) -> None:
        logger.info("📧 [desarrollo] Recuperación para %s · %s%s%s", nombre, get_config().FRONTEND_URL, RUTA_RECUPERACION, token)

    async def enviar_activacion(self, destinatario: str, nombre: str, token: str) -> None:
        logger.info("📧 [desarrollo] Activación para %s · %s%s%s", nombre, get_config().FRONTEND_URL, RUTA_ACTIVACION, token)
