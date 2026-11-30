import sys

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.mi_clima_repository import MiClimaRepository
from src.application.mi_clima_use_case import MiClimaUseCase
from src.core.logger import logger

def main() -> int:
    try:
        logger.info("Mi clima: %s", MiClimaUseCase(MiClimaRepository()).calcular())
        return 0
    except Exception as exc:
        logger.exception("Falló el cálculo de Mi clima: %s", exc)
        return 1

if __name__ == "__main__":
    sys.exit(main())
