import calendar
from dataclasses import asdict
from datetime import date
from typing import Any, Dict, List, Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.domain.anulacion import YaAnulado, validar_motivo_anulacion
from src.domain.cuentas_entities import EstadoFiado, SaldoFiado, SentidoFiado, pesos
from src.ports.outbound.cuentas_repository_port import CuentasRepositoryPort

def _mes(texto: Optional[str], hoy: date) -> tuple[date, date]:
    """'2026-11' → (1 nov, 30 nov). Sin texto: el mes actual."""
    if not texto:
        anio, mes = hoy.year, hoy.month
    else:
        try:
            anio, mes = (int(p) for p in texto.split("-")[:2])
            date(anio, mes, 1)
        except ValueError:
            raise DatosInvalidos("El mes debe ir como AAAA-MM, por ejemplo 2026-11.") from None
    return date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1])

def _a_dict(s: SaldoFiado, hoy: date) -> Dict[str, Any]:
    return {
        "id": s.id,
        "sentido": s.sentido,
        "persona_id": s.persona_id,
        "persona_nombre": s.persona_nombre,
        "total": s.total,
        "pagado": s.pagado,
        "pagado_al_registrar": s.pagado_al_registrar,
        "abonado": s.abonado,
        "saldo": s.saldo,
        "fecha": str(s.fecha),
        "fecha_limite": str(s.fecha_limite) if s.fecha_limite else None,
        "estado": s.estado(hoy),
        "dias": s.dias_sin_pagar(hoy),
        "nota": s.nota,
        "anulado": s.anulado,
    }

def _por_persona(saldos: List[SaldoFiado], hoy: date) -> List[Dict[str, Any]]:
    """'Juan me debe $120.000 en 2 ventas': agrupado por persona, la que más debe primero."""
    grupos: Dict[int, Dict[str, Any]] = {}
    for s in saldos:
        g = grupos.setdefault(s.persona_id, {
            "persona_id": s.persona_id, "persona_nombre": s.persona_nombre,
            "saldo": 0.0, "fiados": 0, "vencidos": 0,
        })
        g["saldo"] = round(g["saldo"] + s.saldo, 2)
        g["fiados"] += 1
        g["vencidos"] += s.estado(hoy) == EstadoFiado.VENCIDO
    return sorted(grupos.values(), key=lambda g: -g["saldo"])

class CuentasUseCases:
    """'Mis cuentas': me deben, debo, los abonos y lo que entró y salió."""

    def __init__(self, cuentas: CuentasRepositoryPort):
        self.cuentas = cuentas

    def personas(self, usuario_id: str) -> List[dict]:
        return self.cuentas.listar_personas(usuario_id)

    def fiados(
        self,
        usuario_id: str,
        sentido: Optional[str] = None,
        pendientes: bool = True,
        persona_id: Optional[int] = None,
        hoy: Optional[date] = None,
    ) -> List[Dict[str, Any]]:
        if sentido:
            try:
                sentido = SentidoFiado.desde_texto(sentido).value
            except ValueError as error:
                raise DatosInvalidos(str(error)) from error
        hoy = hoy or date.today()
        return [_a_dict(s, hoy) for s in self.cuentas.saldos(usuario_id, sentido, pendientes, persona_id)]

    def detalle(self, fiado_id: int, usuario_id: str, hoy: Optional[date] = None) -> Dict[str, Any]:
        """El fiado con su saldo y los registros que lo forman: la venta (o los gastos) y los abonos."""
        saldo = self.cuentas.saldo(fiado_id, usuario_id)
        if not saldo:
            raise RecursoNoEncontrado("Fiado no encontrado.")
        return {**_a_dict(saldo, hoy or date.today()), **self.cuentas.registros(fiado_id, usuario_id)}

    def abonar(
        self,
        usuario_id: str,
        fiado_id: int,
        valor: float,
        fecha: Optional[date] = None,
        nota: Optional[str] = None,
        hoy: Optional[date] = None,
    ) -> Dict[str, Any]:
        hoy = hoy or date.today()
        fecha = fecha or hoy
        if fecha > hoy:
            raise DatosInvalidos("El abono no puede tener fecha futura.")
        try:
            resultado = self.cuentas.registrar_abono(usuario_id, fiado_id, valor, fecha, nota)
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        if resultado is None:
            raise RecursoNoEncontrado("Fiado no encontrado.")
        abono, saldo = resultado
        quien = saldo.persona_nombre
        if saldo.sentido == SentidoFiado.ME_DEBEN:
            frase = f"{quien} te abonó {pesos(abono['valor'])}."
        else:
            frase = f"Le abonaste {pesos(abono['valor'])} a {quien}."
        frase += " La deuda quedó saldada." if saldo.saldo <= 0 else f" Falta {pesos(saldo.saldo)}."
        return {"mensaje": frase, "abono": abono, "fiado": _a_dict(saldo, hoy)}

    def anular_abono(self, usuario_id: str, abono_id: int, motivo: str) -> Dict[str, Any]:
        try:
            motivo = validar_motivo_anulacion(motivo)
            saldo = self.cuentas.anular_abono(usuario_id, abono_id, motivo)
        except (ValueError, YaAnulado) as error:
            raise DatosInvalidos(str(error)) from error
        if saldo is None:
            raise RecursoNoEncontrado("Abono no encontrado.")
        return {
            "mensaje": f"Abono anulado. Ahora falta {pesos(saldo.saldo)}.",
            "fiado": _a_dict(saldo, date.today()),
        }

    def resumen(self, usuario_id: str, mes: Optional[str] = None, hoy: Optional[date] = None) -> Dict[str, Any]:
        """La pantalla 'Mis cuentas'."""
        hoy = hoy or date.today()
        desde, hasta = _mes(mes, hoy)
        me_deben = self.cuentas.saldos(usuario_id, SentidoFiado.ME_DEBEN.value)
        debo = self.cuentas.saldos(usuario_id, SentidoFiado.DEBO.value)
        flujo = self.cuentas.flujo(usuario_id, desde, hasta)

        def bloque(saldos: List[SaldoFiado]) -> Dict[str, Any]:
            return {
                "total": round(sum(s.saldo for s in saldos), 2),
                "vencidos": sum(s.estado(hoy) == EstadoFiado.VENCIDO for s in saldos),
                "por_persona": _por_persona(saldos, hoy),
            }

        return {
            "me_deben": bloque(me_deben),
            "debo": bloque(debo),
            "mes": {
                "desde": str(desde),
                "hasta": str(hasta),
                **asdict(flujo),
                "neto": flujo.neto,
            },
        }
