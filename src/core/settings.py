from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple, Type
from urllib.parse import quote_plus

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from src.core.secretos import ALIAS, ENTORNOS_LOCALES, SECRETOS, credencial_azure, obtener_secreto

logger = logging.getLogger(__name__)

def _cargar_app_configuration() -> Dict[str, Any]:
    """
    Claves de Azure App Configuration: primero las sin etiqueta y encima las de la etiqueta del
    entorno (ENTORNO=produccion → etiqueta "produccion"). Se copian también a os.environ (sin
    pisar las que ya existan), para que el código que usa os.getenv las vea.
    Los secretos no se guardan en App Configuration: van en Key Vault.
    """
    endpoint = (os.getenv("APP_CONFIGURATION_ENDPOINT") or "").strip()
    if not endpoint:
        return {}
    try:
        from azure.appconfiguration.provider import SettingSelector, load
    except ImportError:
        logger.warning("APP_CONFIGURATION_ENDPOINT está definido, pero falta el paquete azure-appconfiguration-provider.")
        return {}

    etiqueta = os.getenv("ENTORNO", "desarrollo").strip().lower()
    try:
        mapa = load(
            endpoint=endpoint,
            credential=credencial_azure(),
            selects=[SettingSelector(key_filter="*"), SettingSelector(key_filter="*", label_filter=etiqueta)],
        )
        valores = {str(k): v for k, v in dict(mapa).items()}
    except Exception:
        logger.exception("No se pudo leer Azure App Configuration; se sigue con variables de entorno y .env")
        return {}

    for clave, valor in valores.items():
        if clave in SECRETOS or clave in ALIAS:
            logger.warning("La clave %s está en App Configuration: los secretos deben ir en Key Vault. Se ignora.", clave)
            continue
        if valor is not None:
            os.environ.setdefault(clave, str(valor))
    logger.info("Azure App Configuration: %s claves (etiqueta %s)", len(valores), etiqueta)
    return {k: v for k, v in valores.items() if k not in SECRETOS and k not in ALIAS}

class FuenteAppConfiguration(PydanticBaseSettingsSource):
    """Azure App Configuration como fuente de pydantic-settings."""

    def get_field_value(self, field, field_name):
        return None, field_name, False

    def __call__(self) -> Dict[str, Any]:
        return _cargar_app_configuration()

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=True)

    ENTORNO: str = "desarrollo"
    APP_CONFIGURATION_ENDPOINT: Optional[str] = None
    KEY_VAULT_NAME: Optional[str] = None
    USAR_IDENTIDAD_ADMINISTRADA: bool = False
    IDENTIDAD_ADMINISTRADA_CLIENT_ID: Optional[str] = None
    NOTIFICACIONES_API_URL: Optional[str] = None
    NOTIFICACIONES_CANAL: str = Field("Agro Inventory", min_length=1, max_length=60)
    PLANTILLA_RECUPERACION: str = Field("agro-recuperacion-clave", pattern=r"^[a-z0-9-]{3,64}$")
    PLANTILLA_ACTIVACION: str = Field("agro-activacion-cuenta", pattern=r"^[a-z0-9-]{3,64}$")
    LINEA_ATENCION: str = Field("+57 323 254 0606", pattern=r"^[0-9 +()-]{7,25}$")
    LINEA_ATENCION_TEL: str = Field("+573232540606", pattern=r"^\+?[0-9]{7,15}$")
    MINUTOS_VIGENCIA_RECUPERACION: int = Field(60, ge=10, le=1440)
    HORAS_VIGENCIA_ACTIVACION: int = Field(72, ge=1, le=720)
    DB_POOL_SIZE: int = Field(10, ge=1, le=50)
    DB_POOL_EXTRA: int = Field(20, ge=0, le=100)
    DB_POOL_ESPERA_SEGUNDOS: int = Field(10, ge=1, le=60)
    DB_NOMBRE_APLICACION: str = Field("agro-api", max_length=60)
    DB_HOST: Optional[str] = None
    DB_PORT: int = 5432
    DB_NAME: Optional[str] = None
    DB_USER: Optional[str] = None
    DB_SSLMODE: str = "prefer"
    POSTGRES_URL: Optional[str] = None
    VISION_PROVIDER: str = "gemini"
    VISION_MODEL_CODE: str = "vision_v1"
    VISION_TAMANO_MAXIMO_IMAGEN: int = Field(1024, ge=256, le=4096)
    VISION_CALIDAD_JPEG: int = Field(85, ge=30, le=100)
    VISION_RESOLUCION_RECOMENDADA: int = Field(800, ge=100, le=8000)
    VISION_VERIFICAR: bool = True
    VISION_MAX_RECORTES: int = Field(12, ge=1, le=30)
    VISION_UMBRAL_CONFIANZA: float = Field(0.85, ge=0, le=1)
    VISION_CONFIANZA_PARA_CAMBIAR: float = Field(0.6, ge=0, le=1)
    VISION_LADO_RECORTE: int = Field(768, ge=128, le=2048)
    VISION_LADO_RECORTE_MINIMO: int = Field(250, ge=50, le=2048)
    VISION_MARGEN_RECORTE: float = Field(0.08, ge=0, le=0.5)
    VISION_DEBUG_DIR: Optional[str] = None
    DIAS_PROYECCION: int = Field(7, ge=1, le=90)
    DIAS_COSTOS: int = Field(90, ge=7, le=365)
    CONSEJOS_POR_LLAMADA: int = Field(8, ge=1, le=30)
    LLAMADAS_EN_PARALELO: int = Field(3, ge=1, le=10)
    UMBRAL_MINIMO_INICIAL: float = Field(1.0, ge=0)
    MAXIMO_ARCHIVOS: int = Field(15, ge=1, le=100)
    MAXIMO_MB_POR_ARCHIVO: int = Field(25, ge=1, le=200)
    LIMITE_MAXIMO_CONSUMO_IA: int = Field(500, ge=10, le=5000)
    SIPSA_WSDL_URL: str = "https://appweb.dane.gov.co/sipsaWS/SrvSipsaUpraBeanService?WSDL"
    SIPSA_SEMANAS_EN_MEMORIA: int = Field(18, ge=4, le=104)
    SIPSA_DIAS_MAXIMOS_DESACTUALIZADO: int = Field(21, ge=1, le=90)
    BOLETINES_URL_ANIO: str = (
        "https://www.dane.gov.co/index.php/estadisticas-por-tema/agropecuario/"
        "sistema-de-informacion-de-precios-sipsa/mayoristas-boletin-semanal-1/boletin-mayorista-semanal-{anio}"
    )

    ONI_URL: str = "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/enso/oni/v6/"
    ML_TIPO_APP: str = "lightgbm_semanal_central"
    ML_TIPOS: Optional[str] = None
    ML_DIAS_ENTRE_ENTRENAMIENTOS: int = 28
    INGESTA_SIPSA_HORA: str = "05:00"
    INGESTA_REINTENTO_MINUTOS: int = Field(60, ge=1, le=720)
    INGESTA_MAXIMOS_REINTENTOS: int = Field(3, ge=1, le=10)
    BOLETINES_DIR: str = "datos/boletines_semanales"
    MICROSOFT_SENDER_EMAIL: Optional[str] = None

    @field_validator("BOLETINES_URL_ANIO")
    @classmethod
    def _url_con_anio(cls, valor: str) -> str:
        if "{anio}" not in valor:
            raise ValueError("BOLETINES_URL_ANIO debe contener {anio}, que se reemplaza por cada año")
        return valor

    @field_validator("INGESTA_SIPSA_HORA")
    @classmethod
    def _hora_valida(cls, valor: str) -> str:
        try:
            hora, minuto = (int(x) for x in valor.strip().split(":"))
            assert 0 <= hora <= 23 and 0 <= minuto <= 59
        except Exception:
            raise ValueError("INGESTA_SIPSA_HORA debe tener el formato HH:MM, por ejemplo 05:00")
        return f"{hora:02d}:{minuto:02d}"

    @classmethod
    def settings_customise_sources(
        cls, settings_cls: Type[BaseSettings], init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource, dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> Tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, env_settings, FuenteAppConfiguration(settings_cls), dotenv_settings, file_secret_settings)

    @property
    def es_local(self) -> bool:
        return self.ENTORNO.strip().lower() in ENTORNOS_LOCALES

    @property
    def MAXIMO_BYTES_POR_ARCHIVO(self) -> int:
        return self.MAXIMO_MB_POR_ARCHIVO * 1024 * 1024

    @property
    def DATABASE_URL(self) -> str:
        if self.DB_HOST:
            clave = quote_plus(obtener_secreto("DB_PASSWORD"))
            return (f"postgresql://{quote_plus(self.DB_USER or '')}:{clave}@{self.DB_HOST}:{self.DB_PORT}/"
                    f"{self.DB_NAME}?sslmode={self.DB_SSLMODE}")
        return obtener_secreto("DATABASE_URL")

    @property
    def DATABASE_URL_OCULTA(self) -> str:
        """Para registros: la cadena de conexión sin la contraseña."""
        if self.DB_HOST:
            return f"postgresql://{self.DB_USER}:****@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?sslmode={self.DB_SSLMODE}"
        url = obtener_secreto("DATABASE_URL", obligatorio=False) or ""
        if "@" in url and "://" in url:
            esquema, resto = url.split("://", 1)
            credenciales, servidor = resto.rsplit("@", 1)
            return f"{esquema}://{credenciales.split(':')[0]}:****@{servidor}"
        return url

    @property
    def GEMINI_API_KEY(self) -> Optional[str]:
        return obtener_secreto("GEMINI_API_KEY", obligatorio=False)

    def __getattr__(self, nombre: str) -> Any:
        """
        Compatibilidad con campos que el código pida y no estén declarados aquí:
        un secreto conocido → servicio de secretos; un NOMBRE_EN_MAYÚSCULAS → variable de entorno
        (como texto). Si no existe, AttributeError: así getattr(config, "X", por_defecto) usa su
        valor por defecto. Lo recomendable es declarar el campo aquí, con tipo y valor por defecto.
        """
        if nombre.startswith("_"):
            return super().__getattr__(nombre)
        if nombre in SECRETOS or nombre in ALIAS:
            valor = obtener_secreto(nombre, obligatorio=False)
        elif nombre.isupper():
            valor = os.getenv(nombre)
        else:
            return super().__getattr__(nombre)
        if valor is None:
            raise AttributeError(f"{nombre} no está configurado (ni como variable de entorno ni como secreto)")
        return valor

def _exportar_al_entorno(config: Settings) -> None:
    """Lo que vino del .env o de App Configuration, también en os.environ (para el código con os.getenv)."""
    for campo in config.model_fields_set:
        valor = getattr(config, campo)
        if valor is not None:
            os.environ.setdefault(campo, str(valor).lower() if isinstance(valor, bool) else str(valor))

def _registrar_estado(config: Settings) -> None:
    logger.info("Configuración cargada · entorno %s · App Configuration: %s · Key Vault: %s · identidad administrada: %s",
                config.ENTORNO, "sí" if config.APP_CONFIGURATION_ENDPOINT else "no",
                config.KEY_VAULT_NAME or "no", "sí" if config.USAR_IDENTIDAD_ADMINISTRADA else "no")
    if config.es_local:
        for nombre in ("DATABASE_URL", "GEMINI_API_KEY", "MICROSOFT_CLIENT_SECRET"):
            logger.info("   %s: %s", nombre, "encontrado" if obtener_secreto(nombre, obligatorio=False) else "NO ENCONTRADO")

@lru_cache(maxsize=1)
def get_config() -> Settings:
    config = Settings()
    _exportar_al_entorno(config)
    _registrar_estado(config)
    return config

settings = get_config()
