from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

ENTORNOS_LOCALES = {"desarrollo", "local", "dev"}
CARPETA_DOCKER_SECRETS = Path(os.getenv("CARPETA_SECRETOS", "/run/secrets"))

SECRETOS: Dict[str, str] = {
    "DATABASE_URL": "DATABASE-URL",
    "DB_PASSWORD": "DB-PASSWORD",
    "GEMINI_API_KEY": "GEMINI-API-KEY",
    "POSTGRES_KEY": "POSTGRES-KEY",
    "MICROSOFT_TENANT_ID": "MICROSOFT-TENANT-ID",
    "MICROSOFT_CLIENT_ID": "MICROSOFT-CLIENT-ID",
    "MICROSOFT_CLIENT_SECRET": "MICROSOFT-CLIENT-SECRET",
    "JWT_SECRET_KEY": "JWT-SECRET-KEY",
    "NOTIFICATIONS_API_TOKEN": "NOTIFICATIONS-API-TOKEN",
}

ALIAS: Dict[str, str] = {"GOOGLE_API_KEY": "GEMINI_API_KEY"}

class SecretoNoEncontrado(RuntimeError):
    pass

def credencial_azure():
    """Identidad administrada si se pidió; si no, DefaultAzureCredential (local: az login)."""
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

    if os.getenv("USAR_IDENTIDAD_ADMINISTRADA", "false").strip().lower() in ("1", "true", "si", "sí"):
        client_id = os.getenv("IDENTIDAD_ADMINISTRADA_CLIENT_ID") or None
        logger.info("Secretos: autenticación con identidad administrada%s", " (asignada por el usuario)" if client_id else "")
        return ManagedIdentityCredential(client_id=client_id)
    return DefaultAzureCredential()

class GestorSecretos:
    """Un solo gestor por proceso (ver obtener_gestor). Seguro para varios hilos."""

    def __init__(self) -> None:
        self.entorno = os.getenv("ENTORNO", "desarrollo").strip().lower()
        self.es_local = self.entorno in ENTORNOS_LOCALES
        self.key_vault = (os.getenv("KEY_VAULT_NAME") or "").strip() or None
        self._cache: Dict[str, str] = {}
        self._candado = threading.Lock()
        self._cliente = None
        self._dotenv: Optional[Dict[str, str]] = None
        if self.key_vault and not self.es_local:
            logger.info("Secretos: Azure Key Vault '%s' (entorno %s)", self.key_vault, self.entorno)
        elif not self.es_local:
            logger.info("Secretos: Docker secrets o variables de entorno (entorno %s, sin Key Vault)", self.entorno)
        else:
            logger.info("Secretos: modo desarrollo (.env y variables de entorno)")

    def _desde_key_vault(self, nombre: str) -> Optional[str]:
        from azure.core.exceptions import ResourceNotFoundError
        from azure.keyvault.secrets import SecretClient

        if self._cliente is None:
            self._cliente = SecretClient(vault_url=f"https://{self.key_vault}.vault.azure.net", credential=credencial_azure())
        nombre_kv = SECRETOS.get(nombre, nombre.replace("_", "-"))
        try:
            return self._cliente.get_secret(nombre_kv).value or None
        except ResourceNotFoundError:
            return None
        except Exception as error:
            raise SecretoNoEncontrado(
                f"No se pudo leer {nombre_kv} de Key Vault '{self.key_vault}': {type(error).__name__}. "
                "Revisa que la identidad tenga el rol 'Key Vault Secrets User' y que la bóveda exista."
            ) from error

    @staticmethod
    def _desde_docker_secrets(nombre: str) -> Optional[str]:
        for archivo in (CARPETA_DOCKER_SECRETS / nombre, CARPETA_DOCKER_SECRETS / nombre.lower()):
            if archivo.is_file():
                return archivo.read_text(encoding="utf-8").strip() or None
        return None

    def _desde_entorno(self, nombre: str) -> Optional[str]:
        valor = os.getenv(nombre)
        if valor:
            return valor
        if self.es_local:
            if self._dotenv is None:
                try:
                    from dotenv import dotenv_values
                    self._dotenv = {k: v for k, v in dotenv_values(".env").items() if v}
                except Exception:
                    self._dotenv = {}
            return self._dotenv.get(nombre)
        return None

    def obtener(self, nombre: str, obligatorio: bool = True) -> Optional[str]:
        nombre = ALIAS.get(nombre, nombre)
        if nombre in self._cache:
            return self._cache[nombre]
        with self._candado:
            if nombre in self._cache:
                return self._cache[nombre]
            valor, fuente = None, None
            if self.key_vault and not self.es_local:
                try:
                    valor, fuente = self._desde_key_vault(nombre), "Key Vault"
                except SecretoNoEncontrado as error:
                    if obligatorio:
                        raise
                    logger.warning("%s Se continúa sin el secreto %s.", error, nombre)
                    return None
            if not valor:
                valor, fuente = self._desde_docker_secrets(nombre), "Docker secrets"
            if not valor:
                viejo = next((a for a, n in ALIAS.items() if n == nombre), None)
                valor, fuente = self._desde_entorno(nombre) or (self._desde_entorno(viejo) if viejo else None), "entorno"
            if not valor:
                if obligatorio:
                    raise SecretoNoEncontrado(
                        f"No se encontró el secreto {nombre} (entorno '{self.entorno}'"
                        + (f", Key Vault '{self.key_vault}' como {SECRETOS.get(nombre, nombre.replace('_', '-'))}" if self.key_vault else "")
                        + "). Revisa la configuración de secretos."
                    )
                return None
            self._cache[nombre] = valor
            logger.info("Secreto %s cargado desde %s", nombre, fuente)
            return valor

    def limpiar_cache(self) -> None:
        """Tras rotar un secreto en Key Vault: se vuelve a leer en el próximo uso."""
        with self._candado:
            self._cache.clear()

@lru_cache(maxsize=1)
def obtener_gestor() -> GestorSecretos:
    return GestorSecretos()

def obtener_secreto(nombre: str, obligatorio: bool = True) -> Optional[str]:
    return obtener_gestor().obtener(nombre, obligatorio)
