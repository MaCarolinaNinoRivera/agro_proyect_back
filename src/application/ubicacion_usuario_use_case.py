from datetime import datetime, timezone
from typing import Any, Dict, Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.domain.security_entities import CLIMAS_FINCA
from src.ports.outbound.geo_repository_port import GeoRepositoryPort
from src.ports.outbound.user_repository_port import UserRepositoryPort

class UbicacionUsuarioUseCase:
    """El campesino confirma o cambia el municipio de su finca (y, si quiere, su clima)."""

    def __init__(self, user_repository: UserRepositoryPort, geo_repository: GeoRepositoryPort):
        self.user_repository = user_repository
        self.geo_repository = geo_repository

    def confirmar(self, usuario_id: str, municipio_codigo: str, clima_finca: Optional[str] = None) -> Dict[str, Any]:
        municipio = self.geo_repository.obtener_municipio(municipio_codigo)
        if municipio is None:
            raise DatosInvalidos("El municipio elegido no existe.")
        if clima_finca is not None and clima_finca not in CLIMAS_FINCA:
            raise DatosInvalidos("El clima de la finca debe ser frío, templado o caliente.")

        cambios: Dict[str, Any] = {
            "municipio_codigo": municipio.codigo,
            "municipio_confirmado_en": datetime.now(timezone.utc),
        }
        if municipio.ciudad_sipsa_cercana_id is not None:
            cambios["ciudad_id"] = municipio.ciudad_sipsa_cercana_id
        if clima_finca is not None:
            cambios["clima_finca"] = clima_finca

        usuario = self.user_repository.actualizar_usuario(usuario_id, cambios)
        if usuario is None:
            raise RecursoNoEncontrado("El usuario no existe.")

        return {
            "mensaje": f"Listo. Tu finca queda en {municipio.nombre_completo}.",
            "municipio_codigo": municipio.codigo,
            "municipio_nombre": municipio.nombre_completo,
            "piso_termico": municipio.piso_termico,
            "ciudad_id": usuario.ciudad_id,
            "clima_finca": usuario.clima_finca,
            "municipio_confirmado_en": usuario.municipio_confirmado_en,
        }
