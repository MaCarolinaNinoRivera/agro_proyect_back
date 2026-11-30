from abc import ABC, abstractmethod

class EmailServicePort(ABC):
    """Correos transaccionales de seguridad. El enlace lo arma la plantilla: aquí solo viaja el token."""

    @abstractmethod
    async def enviar_recuperacion(self, destinatario: str, nombre: str, token: str) -> None:
        """'Olvidé mi contraseña': enlace para crear una nueva."""

    @abstractmethod
    async def enviar_activacion(self, destinatario: str, nombre: str, token: str) -> None:
        """Cuenta creada por un administrador: enlace para crear la contraseña y activarla."""
