from abc import ABC, abstractmethod
from typing import Optional, List
from src.domain.security_entities import Usuario

class UserRepositoryPort(ABC):
    @abstractmethod
    def obtener_usuario_por_email(self, email: str) -> Optional[Usuario]:
        pass

    @abstractmethod
    def obtener_usuario_por_id(self, usuario_id: str) -> Optional[Usuario]:
        pass

    @abstractmethod
    def guardar_usuario(self, usuario: Usuario) -> Usuario:
        pass

    @abstractmethod
    def listar_usuarios(self) -> List[Usuario]:
        pass

    @abstractmethod
    def actualizar_usuario(self, usuario_id: str, datos: dict) -> Optional[Usuario]:
        pass

    @abstractmethod
    def eliminar_usuario(self, usuario_id: str) -> bool:
        pass

    @abstractmethod
    def registrar_sesion(self, usuario_id: str, jti: str, token_expiracion) -> None:
        pass

    @abstractmethod
    async def buscar_por_email(self, email: str) -> Optional[dict]:
        pass

    @abstractmethod
    async def actualizar_password(self, usuario_id: str, nuevo_password_hash: str) -> bool:
        pass

    @abstractmethod
    async def guardar_token_recuperacion(self, usuario_id: str, token_hash: str, expiracion) -> None:
        pass

    @abstractmethod
    async def verificar_y_consumir_token(self, token_hash: str) -> Optional[str]:
        pass
