from typing import Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.ports.outbound.user_repository_port import UserRepositoryPort

ROL_ADMIN = 1
ROL_ASESOR = 2
ROL_USUARIO = 3
ROLES_PERMITIDOS = {ROL_ADMIN, ROL_ASESOR, ROL_USUARIO}

def validar_rol(rol_id: int) -> None:
    if rol_id not in ROLES_PERMITIDOS:
        raise DatosInvalidos(
            f"El rol_id '{rol_id}' no es válido. Roles permitidos: {sorted(ROLES_PERMITIDOS)}"
        )

def validar_ciudad(repo: UserRepositoryPort, ciudad_id: Optional[int]) -> None:
    if ciudad_id is None:
        return
    if ciudad_id <= 0:
        raise DatosInvalidos("El ID de la ciudad debe ser mayor que cero.")
    if not repo.existe_ciudad(ciudad_id):
        raise RecursoNoEncontrado(f"La ciudad con ID '{ciudad_id}' no existe o no está activa.")
