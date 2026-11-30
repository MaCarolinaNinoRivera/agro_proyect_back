from datetime import date, timedelta
from typing import Optional

from src.adapters.outbound.database.precios_mercado_repository import PreciosMercadoRepository
from src.adapters.outbound.market.sipsa_dane_adapter import SipsaDaneAdapter
from src.core.logger import logger

OPERACION_BASE_DATOS = "mercado.precios_diarios" 
logger.info(f"⚠️ OPERACION_BASE_DATOS={OPERACION_BASE_DATOS}")

class SipsaBaseDatosAdapter(SipsaDaneAdapter):
    def __init__(
        self,
        repositorio: Optional[PreciosMercadoRepository] = None,
        dias_maximos_desactualizado: int = 4,
        **kwargs,
    ):
        kwargs.setdefault("cache_ttl_segundos", 30 * 60)
        super().__init__(**kwargs)
        self.repositorio = repositorio or PreciosMercadoRepository()
        self.dias_maximos_desactualizado = dias_maximos_desactualizado

    def _descargar_registros(self) -> tuple[list[dict], str]:
        try:
            fecha_max = self.repositorio.fecha_mas_reciente()
            if fecha_max and (date.today() - fecha_max).days <= self.dias_maximos_desactualizado:
                registros = self.repositorio.leer_precios_desde(fecha_max - timedelta(days=self.dias_historial))
                if registros:
                    logger.info("SIPSA desde la base: %s registros (hasta %s)", len(registros), fecha_max)
                    return registros, OPERACION_BASE_DATOS
            logger.warning(
                "Precios SIPSA en la base vacíos o desactualizados (último: %s). Se consulta el servicio del DANE.",
                fecha_max,
            )
        except Exception as exc:
            logger.warning("No se pudo leer SIPSA de la base (%s). Se consulta el servicio del DANE.", exc)
        return super()._descargar_registros()
