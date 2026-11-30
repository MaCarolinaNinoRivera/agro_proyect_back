from typing import Any, Dict, List, Optional

from src.application.errors import OperacionFallida, RecursoNoEncontrado
from src.application.user_rules import validar_ciudad, validar_rol
from src.domain.security_entities import Usuario
from src.ports.outbound.user_repository_port import UserRepositoryPort

class ManageUsersUseCase:
    def __init__(self, user_repository: UserRepositoryPort):
        self.user_repository = user_repository

    def listar_usuarios(self) -> List[Usuario]:
        return self.user_repository.listar_usuarios()

    def obtener_usuario_por_id(self, usuario_id: str) -> Dict[str, Any]:
        usuario = self.user_repository.obtener_usuario_con_detalles_por_id(usuario_id)
        if not usuario:
            raise RecursoNoEncontrado(f"El usuario con ID '{usuario_id}' no fue encontrado.")
        return usuario

    def obtener_mi_perfil(self, usuario_id: str) -> Dict[str, Any]:
        """
        Perfil del usuario autenticado: nombre, rol y ciudad (sin contraseña).
        Lo usa el front para precargar, por ejemplo, la ciudad en Tendencias.
        """
        perfil = self.user_repository.obtener_usuario_con_detalles_por_id(usuario_id)
        if not perfil:
            raise RecursoNoEncontrado("No se encontró tu usuario.")
        return perfil

    def actualizar_usuario(
        self,
        usuario_id: str,
        nombre: Optional[str] = None,
        rol_id: Optional[int] = None,
        activo: Optional[bool] = None,
        ciudad_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not self.user_repository.obtener_usuario_por_id(usuario_id):
            raise RecursoNoEncontrado(f"El usuario con ID '{usuario_id}' no fue encontrado.")

        datos: Dict[str, Any] = {}
        if nombre is not None:
            datos["nombre"] = nombre.strip()
        if rol_id is not None:
            validar_rol(rol_id)
            datos["rol_id"] = rol_id
        if activo is not None:
            datos["activo"] = activo
        if ciudad_id is not None:
            validar_ciudad(self.user_repository, ciudad_id)
            datos["ciudad_id"] = ciudad_id

        actualizado = self.user_repository.actualizar_usuario(usuario_id, datos)
        if not actualizado:
            raise OperacionFallida(f"No se pudo actualizar el usuario con ID '{usuario_id}'.")

        return {
            "id": actualizado.id,
            "nombre": actualizado.nombre,
            "rol_id": actualizado.rol_id,
            "ciudad_id": actualizado.ciudad_id,
            "activo": actualizado.activo,
            "mensaje": "Usuario actualizado exitosamente",
        }

    def eliminar_usuario(self, usuario_id: str) -> Dict[str, str]:
        if not self.user_repository.eliminar_usuario(usuario_id):
            raise RecursoNoEncontrado(f"No se encontró el usuario con ID '{usuario_id}' para eliminar.")
        return {"mensaje": "Usuario eliminado exitosamente"}
