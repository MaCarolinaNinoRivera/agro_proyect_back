import os
import smtplib
from email.message import EmailMessage

class SMTPEmailService:
    async def enviar_correo_recuperacion(
        self,
        email: str,
        token: str,
    ) -> None:

        smtp_host = os.getenv("SMTP_HOST")
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        smtp_user = os.getenv("SMTP_USER")
        smtp_password = os.getenv("SMTP_PASSWORD")
        frontend_url = os.getenv(
            "FRONTEND_URL",
            "http://localhost:8081"
        )

        enlace_recuperacion = (
            f"{frontend_url}/reset-password"
            f"?token={token}"
        )

        mensaje = EmailMessage()

        mensaje["Subject"] = "Recuperación de contraseña"
        mensaje["From"] = smtp_user
        mensaje["To"] = email

        mensaje.set_content(
            f"""
                Hola,

                Hemos recibido una solicitud para restablecer tu contraseña.

                Puedes hacerlo utilizando el siguiente enlace:

                {enlace_recuperacion}

                Este enlace será válido durante 1 hora.

                Si no solicitaste este cambio, puedes ignorar este correo.

                Saludos,
                Equipo de la aplicación
            """
        )

        with smtplib.SMTP(smtp_host, smtp_port) as servidor:
            servidor.starttls()
            servidor.login(smtp_user, smtp_password)
            servidor.send_message(mensaje)
