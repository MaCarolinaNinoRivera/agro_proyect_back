import time
import inspect
from functools import wraps
from src.core.logger import logger

def log_time(func):
    @wraps(func)
    async def async_wrapper(*args, **kwargs):
        start = time.perf_counter()
        logger.info(f"➡️ Iniciando: {func.__name__}")
        try:
            result = await func(*args, **kwargs)
            return result
        except Exception as e:
            logger.error(f"❌ Error en {func.__name__}: {str(e)}")
            raise
        finally:
            end = time.perf_counter()
            logger.info(f"⏱️ {func.__name__} completado en {end - start:.4f}s")

    @wraps(func)
    def sync_wrapper(*args, **kwargs):
        start = time.perf_counter()
        logger.info(f"➡️ Iniciando: {func.__name__}")
        try:
            result = func(*args, **kwargs)
            return result
        except Exception as e:
            logger.error(f"❌ Error en {func.__name__}: {str(e)}")
            raise
        finally:
            end = time.perf_counter()
            logger.info(f"⏱️ {func.__name__} completado en {end - start:.4f}s")

    return async_wrapper if inspect.iscoroutinefunction(func) else sync_wrapper
