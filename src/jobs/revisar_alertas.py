from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.alertas_repository import PostgresAlertasRepository
from src.application.alertas_use_cases import AlertasUseCases
from src.core.logger import logger

def precios_de_panorama():
    """Las tarjetas de Panorama de un usuario, con 27 semanas de historia (como en la API)."""
    from src.adapters.inbound.http.visual_routes import get_visual_use_cases
    visual = get_visual_use_cases()
    return lambda usuario_id: visual.mis_productos(usuario_id, 27)

def main() -> int:
    try:
        resultado = AlertasUseCases(PostgresAlertasRepository(), precios=precios_de_panorama()).revisar_todos()
    except Exception as exc:
        logger.warning("Revisión de alertas falló: %s", exc)
        return 1
    logger.info("Alertas del día: %s usuarios revisados, %s alertas nuevas",
                resultado["usuarios"], resultado["alertas_nuevas"])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
