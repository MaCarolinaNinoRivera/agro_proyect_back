from abc import ABC, abstractmethod
from datetime import date
from typing import List, Optional, Tuple

from src.domain.cuentas_entities import FlujoMes, Persona, SaldoFiado

class CuentasRepositoryPort(ABC):
    """Personas, fiados (con saldo calculado), abonos y lo que entró y salió."""

    @abstractmethod
    def persona(self, usuario_id: str, nombre: str) -> Persona:
        """La persona con ese nombre (sin importar mayúsculas ni espacios); si no existe, la crea."""

    @abstractmethod
    def listar_personas(self, usuario_id: str) -> List[dict]: ...

    @abstractmethod
    def saldos(
        self, usuario_id: str, sentido: Optional[str] = None, solo_pendientes: bool = True,
        persona_id: Optional[int] = None,
    ) -> List[SaldoFiado]: ...

    @abstractmethod
    def saldo(self, fiado_id: int, usuario_id: str) -> Optional[SaldoFiado]: ...

    @abstractmethod
    def registros(self, fiado_id: int, usuario_id: str) -> dict: ...

    @abstractmethod
    def registrar_abono(
        self, usuario_id: str, fiado_id: int, valor: float, fecha: date, nota: Optional[str]
    ) -> Optional[Tuple[dict, SaldoFiado]]:
        """Valida contra el saldo con el fiado bloqueado. None si el fiado no existe."""

    @abstractmethod
    def anular_abono(self, usuario_id: str, abono_id: int, motivo: str) -> Optional[SaldoFiado]: ...

    @abstractmethod
    def flujo(self, usuario_id: str, desde: date, hasta: date) -> FlujoMes: ...
