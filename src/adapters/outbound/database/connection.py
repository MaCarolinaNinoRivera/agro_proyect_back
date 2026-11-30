import logging
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

from src.core.settings import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    engine = create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_POOL_EXTRA,
        pool_timeout=settings.DB_POOL_ESPERA_SEGUNDOS,
        pool_recycle=1800,
        connect_args={"application_name": settings.DB_NOMBRE_APLICACION},
    )

    @event.listens_for(engine, "checkout")
    def _avisar_si_esta_lleno(*_):
        pool = engine.pool
        ocupadas = pool.checkedout()
        if ocupadas >= settings.DB_POOL_SIZE + settings.DB_POOL_EXTRA - 2:
            logger.warning("Pool de la base casi lleno: %s conexiones ocupadas de %s (%s)",
                           ocupadas, settings.DB_POOL_SIZE + settings.DB_POOL_EXTRA, pool.status())

    return engine
