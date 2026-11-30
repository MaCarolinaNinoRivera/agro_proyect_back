from __future__ import annotations

import hashlib
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection

from src.adapters.outbound.database.connection import get_engine

logger = logging.getLogger(__name__)

CLASE_CANDADOS = 7301

_SQL_VIGENTE = text(
    """
    SELECT EXISTS (
        SELECT 1
        FROM pg_locks
        WHERE locktype = 'advisory'
          AND granted
          AND pid = pg_backend_pid()
          AND classid = CAST(:clase AS oid)
          AND objid = CAST(:clave AS oid)
          AND objsubid = 2
    )
    """
)

class CandadoNoConfiable(RuntimeError):
    """La conexión no conserva el candado entre consultas (pooler en modo transacción)."""

class CandadoProceso:
    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        digest = hashlib.blake2b(nombre.encode("utf-8"), digest_size=4).digest()
        self.clave = int.from_bytes(digest, "big") & 0x7FFFFFFF
        self._conexion: Connection | None = None

    @property
    def _parametros(self) -> dict:
        return {"clase": CLASE_CANDADOS, "clave": self.clave}

    def adquirir(self) -> bool:
        """Intenta tomar el candado sin esperar. True si este proceso lo tiene."""
        if self._conexion is not None:
            return self.sigue_vigente()

        conexion = get_engine().connect().execution_options(isolation_level="AUTOCOMMIT")
        try:
            obtenido = conexion.execute(
                text("SELECT pg_try_advisory_lock(:clase, :clave)"), self._parametros
            ).scalar()
        except Exception:
            conexion.invalidate()
            conexion.close()
            raise

        if not obtenido:
            conexion.close()
            return False

        self._conexion = conexion
        if not self.sigue_vigente():
            self.liberar()
            raise CandadoNoConfiable(
                f"El candado '{self.nombre}' se tomó pero la siguiente consulta no lo ve. "
                "Probablemente DATABASE_URL usa el pooler de Supabase en modo transacción "
                "(puerto 6543). El programador necesita conexión directa o modo sesión (5432)."
            )
        logger.info("Candado '%s' tomado por este proceso.", self.nombre)
        return True

    def sigue_vigente(self) -> bool:
        """Confirma que este proceso todavía tiene el candado. False si la conexión se cayó."""
        if self._conexion is None:
            return False
        try:
            return bool(self._conexion.execute(_SQL_VIGENTE, self._parametros).scalar())
        except Exception as exc:
            logger.warning("Se perdió la conexión del candado '%s': %s", self.nombre, exc)
            self._descartar_conexion()
            return False

    def liberar(self) -> None:
        """Suelta el candado. Si no se puede, descarta la conexión para que la sesión muera."""
        if self._conexion is None:
            return
        try:
            self._conexion.execute(text("SELECT pg_advisory_unlock(:clase, :clave)"), self._parametros)
            self._conexion.close()
            self._conexion = None
            logger.info("Candado '%s' liberado.", self.nombre)
        except Exception:
            self._descartar_conexion()

    def _descartar_conexion(self) -> None:
        if self._conexion is None:
            return
        try:
            self._conexion.invalidate()
            self._conexion.close()
        except Exception:
            pass
        self._conexion = None

    def __enter__(self) -> "CandadoProceso":
        return self

    def __exit__(self, *_exc) -> None:
        self.liberar()
