import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from src.core.logger import logger
from src.core.settings import get_config
from src.ports.outbound.email_service_port import EmailServicePort

ZONA = ZoneInfo("America/Bogota")
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

class ErrorEnvioCorreo(RuntimeError):
    """El correo no se pudo enviar (la API respondió con error o no respondió)."""

def fecha_colombia(momento: datetime | None = None) -> str:
    """'26 de octubre de 2026, 5:42 p. m. (hora de Colombia)', como en las plantillas del banco."""
    m = (momento or datetime.now(ZONA)).astimezone(ZONA)
    hora = m.hour % 12 or 12
    return f"{m.day} de {MESES[m.month - 1]} de {m.year}, {hora}:{m.minute:02d} {'a. m.' if m.hour < 12 else 'p. m.'} (hora de Colombia)"

def vigencia_texto(minutos: int) -> str:
    """60 → '1 hora', 90 → '90 minutos', 4320 → '3 días'."""
    if minutos % 1440 == 0:
        dias = minutos // 1440
        return f"{dias} día" if dias == 1 else f"{dias} días"
    if minutos % 60 == 0:
        horas = minutos // 60
        return f"{horas} hora" if horas == 1 else f"{horas} horas"
    return f"{minutos} minutos"

def enmascarar(correo: str) -> str:
    """Para los registros: 'andrea.gomez@gmail.com' → 'an***@gmail.com'."""
    usuario, _, dominio = correo.partition("@")
    return f"{usuario[:2]}***@{dominio}" if dominio else "***"

def primer_nombre(nombre: str) -> str:
    return (nombre or "").strip().split(" ")[0][:100] or "usuario"

class NotificationsApiEmailService(EmailServicePort):
    def __init__(self, api_url: str, token: str, timeout: float = 10.0):
        self.url = f"{api_url.rstrip('/')}/api/v1/emails"
        self.token = token
        self.timeout = timeout

    def _comunes(self, nombre: str, token: str, minutos: int) -> dict:
        config = get_config()
        return {
            "canal": config.NOTIFICACIONES_CANAL,
            "nombre": primer_nombre(nombre),
            "usuario": (nombre or "").strip()[:100] or "Usuario",
            "fecha": fecha_colombia(),
            "token": token,
            "vigencia": vigencia_texto(minutos),
            "lineaAtencion": config.LINEA_ATENCION,
            "lineaAtencionTel": config.LINEA_ATENCION_TEL,
        }

    async def _enviar(self, plantilla: str, destinatario: str, data: dict) -> None:
        cuerpo = {"templateCode": plantilla, "to": [destinatario], "data": data}
        cabeceras = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Idempotency-Key": str(uuid.uuid4()),
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as cliente:
                r = await cliente.post(self.url, json=cuerpo, headers=cabeceras)
            if r.status_code >= 400:
                raise ErrorEnvioCorreo(f"{plantilla}: la API respondió {r.status_code}: {r.text[:500]}")
        except httpx.HTTPError as e:
            raise ErrorEnvioCorreo(f"{plantilla}: sin respuesta de la API ({type(e).__name__})") from e
        logger.info("📧 Correo %s enviado a %s", plantilla, enmascarar(destinatario))

    async def enviar_recuperacion(self, destinatario: str, nombre: str, token: str) -> None:
        config = get_config()
        await self._enviar(config.PLANTILLA_RECUPERACION, destinatario,
                           self._comunes(nombre, token, config.MINUTOS_VIGENCIA_RECUPERACION))

    async def enviar_activacion(self, destinatario: str, nombre: str, token: str) -> None:
        config = get_config()
        await self._enviar(config.PLANTILLA_ACTIVACION, destinatario,
                           self._comunes(nombre, token, config.HORAS_VIGENCIA_ACTIVACION * 60))
