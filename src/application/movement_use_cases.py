from datetime import date
from typing import Any, Dict, List, Optional, Union

from src.application.batch_use_cases import BatchUseCases
from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.application.product_use_cases import ProductUseCases
from src.domain.anulacion import YaAnulado, validar_motivo_anulacion
from src.domain.cuentas_entities import FiadoConPagos, FiadoNuevo, SentidoFiado, validar_nuevo_total
from src.domain.inventory_entities import MovimientoInventario, StockInsuficiente
from src.domain.siembras_entities import SiembraCerrada, admite_siembra
from src.domain.value_objects import MotivoMovimiento
from src.ports.outbound.batch_repository_port import BatchRepositoryPort
from src.ports.outbound.cuentas_repository_port import CuentasRepositoryPort
from src.ports.outbound.movement_repository_port import MovementRepositoryPort
from src.ports.outbound.product_repository_port import ProductRepositoryPort
from src.ports.outbound.siembra_repository_port import SiembraRepositoryPort

EFECTO_EN_STOCK = {"ENTRADA": 1, "SALIDA": -1}

class _Inferir:
    """Valor por defecto de siembra_id: 'no me dijeron, búscala'. Distinto de None ('sin siembra')."""

    def __repr__(self) -> str:
        return "INFERIR"

INFERIR = _Inferir()
SiembraElegida = Union[int, None, _Inferir]

def _cantidad_legible(valor: float, unidad: Optional[str]) -> str:
    """(2.0, 'unidad') → '2 unidades' · (1.5, 'kg') → '1,5 kg'"""
    numero = f"{valor:g}".replace(".", ",")
    unidad = (unidad or "unidad").strip()
    if valor == 1 or unidad.lower() in {"kg", "g", "l"}:
        return f"{numero} {unidad}"
    return f"{numero} {unidad}{'es' if unidad.endswith(('d', 'l', 'n', 'r')) else 's'}"

def _fecha_de(creado_en: Optional[str]) -> date:
    try:
        return date.fromisoformat(str(creado_en)[:10])
    except (TypeError, ValueError):
        return date.today()

class MovementUseCases:
    """
    Movimientos de inventario: entradas, salidas y ajustes.
    Un movimiento pertenece al dueño de su lote. Las cosechas y las ventas se anotan
    a una siembra; los movimientos no se borran, se anulan.
    """

    def __init__(
        self,
        movimientos: MovementRepositoryPort,
        lotes: BatchRepositoryPort,
        productos: Optional[ProductRepositoryPort] = None,
        siembras: Optional[SiembraRepositoryPort] = None,
        cuentas: Optional[CuentasRepositoryPort] = None,
    ):
        self.movimientos = movimientos
        self.siembras = siembras
        self.cuentas = cuentas
        self._lotes = BatchUseCases(lotes)
        self._productos = ProductUseCases(productos) if productos else None

    def _resolver_siembra(
        self,
        usuario_id: str,
        producto_id: int,
        tipo: str,
        motivo: Optional[str],
        siembra_id: SiembraElegida,
        en_fecha: date,
    ) -> Optional[int]:
        """
        - Si el movimiento no es cosecha ni venta: sin siembra.
        - INFERIR: la siembra de ese producto, si hay una (ver inferir_para_movimiento).
          La repisa (lote) no importa: la cosecha entra a una repisa y sigue siendo de su siembra.
        - None: sin siembra, a propósito ("venta general de la finca").
        - Un id: se valida que sea del usuario y de ese producto, y (si es cosecha) que esté activa.
        """
        if not admite_siembra(tipo, motivo):
            if siembra_id is not INFERIR and siembra_id is not None:
                raise DatosInvalidos("Solo las cosechas y las ventas se anotan a una siembra.")
            return None
        if siembra_id is None or self.siembras is None:
            return None
        if siembra_id is INFERIR:
            return self.siembras.inferir_para_movimiento(usuario_id, producto_id, motivo, en_fecha)

        siembra = self.siembras.obtener(siembra_id, usuario_id)
        if not siembra:
            raise RecursoNoEncontrado("Siembra no encontrada")
        if not siembra.es_de(producto_id):
            raise DatosInvalidos(
                f"La siembra {siembra.nombre} es de otro producto. "
                "Elige una siembra de este producto, o déjalo sin siembra."
            )
        if motivo == "COSECHA":
            try:
                siembra.validar_cosecha()
            except SiembraCerrada as error:
                raise DatosInvalidos(str(error)) from error
        return siembra.id

    def registrar_movimiento(
        self,
        producto_id: int,
        lote_id: int,
        usuario_id: str,
        tipo_movimiento: str,
        motivo_movimiento: str,
        cantidad: float,
        detalles: Optional[dict] = None,
        precio_unitario: Optional[float] = None,
        siembra_id: SiembraElegida = INFERIR,
        fiado: Optional[dict] = None,
    ) -> Dict[str, Any]:
        """
        Registra el movimiento Y actualiza el inventario del lote, en una sola transacción:
        ENTRADA suma, SALIDA resta (nunca por debajo de 0).
        Una cosecha o una venta queda anotada a su siembra: así aparece sola en la siembra,
        sin escribirla dos veces.
        Una venta con fiado ({persona, pagado_ahora, fecha_limite}) es "me quedó debiendo":
        la venta cuenta entera en lo vendido, y el fiado dice cuánto falta cobrar.
        """
        self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        producto = (
            self._productos.obtener_producto_por_id(producto_id, usuario_id) if self._productos else None
        )

        try:
            movimiento = MovimientoInventario(
                id=None,
                producto_id=producto_id,
                lote_id=lote_id,
                usuario_id=usuario_id,
                tipo_movimiento=tipo_movimiento,
                motivo_movimiento=motivo_movimiento,
                cantidad=cantidad,
                detalles=detalles,
                precio_unitario=precio_unitario,
            )
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error

        signo = EFECTO_EN_STOCK.get(movimiento.tipo_movimiento)
        if signo is None:
            raise DatosInvalidos(
                "Para corregir el inventario registra una ENTRADA (suma) o una SALIDA (resta) "
                "con el motivo 'Ajuste manual'."
            )

        movimiento.siembra_id = self._resolver_siembra(
            usuario_id, producto_id,
            movimiento.tipo_movimiento, movimiento.motivo_movimiento,
            siembra_id, date.today(),
        )
        fiado_nuevo, persona_id = self._preparar_fiado(movimiento, usuario_id, fiado)

        try:
            guardado, stock_nuevo = self.movimientos.registrar_y_aplicar_al_stock(
                movimiento, signo * movimiento.cantidad, fiado_nuevo, persona_id
            )
        except StockInsuficiente as error:
            nombre = producto.nombre if producto else "este producto"
            unidad = producto.unidad_medida if producto else None
            raise DatosInvalidos(
                f"Solo tienes {_cantidad_legible(error.disponible, unidad)} de {nombre} en este lote; "
                f"no puedes sacar {_cantidad_legible(error.solicitado, unidad)}."
            ) from error

        return {
            "mensaje": "Movimiento registrado y inventario actualizado",
            "movimiento": guardado,
            "stock_nuevo": stock_nuevo,
        }

    def _preparar_fiado(
        self, movimiento: MovimientoInventario, usuario_id: str, fiado: Optional[dict]
    ) -> tuple[Optional[FiadoNuevo], Optional[int]]:
        if not fiado:
            return None, None
        if not movimiento.es_venta:
            raise DatosInvalidos("Solo una venta puede quedar fiada.")
        if movimiento.precio_unitario is None:
            raise DatosInvalidos("Para fiar, ponle precio a la venta: así sabemos cuánto te deben.")
        if self.cuentas is None:
            raise DatosInvalidos("El fiado no está disponible.")
        try:
            nuevo = FiadoNuevo(
                usuario_id=usuario_id,
                sentido=SentidoFiado.ME_DEBEN.value,
                persona_nombre=fiado.get("persona"),
                total=movimiento.cantidad * movimiento.precio_unitario,
                pagado_ahora=fiado.get("pagado_ahora") or 0,
                fecha=date.today(),
                fecha_limite=fiado.get("fecha_limite"),
                nota=fiado.get("nota"),
            )
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return nuevo, self.cuentas.persona(usuario_id, nuevo.persona_nombre).id

    def anular_movimiento(self, movimiento_id: int, usuario_id: str, motivo: str) -> Dict[str, Any]:
        """
        Anula en vez de borrar: el movimiento deja de contar (en el inventario, en la siembra,
        en las tendencias) y queda la huella de quién, cuándo y por qué.
        """
        actual = self.obtener_movimiento_por_id(movimiento_id, usuario_id)
        if actual.get("anulado"):
            raise DatosInvalidos("Este movimiento ya estaba anulado.")
        try:
            motivo = validar_motivo_anulacion(motivo)
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error

        signo = EFECTO_EN_STOCK.get(actual["tipo_movimiento"])
        if signo is None:
            raise DatosInvalidos("Este movimiento no se puede anular; corrígelo con un ajuste manual.")

        try:
            anulado, stock_nuevo = self.movimientos.anular_y_revertir_stock(
                movimiento_id, usuario_id, motivo, -signo * actual["cantidad"]
            )
        except (YaAnulado, FiadoConPagos) as error:
            raise DatosInvalidos(str(error)) from error
        except StockInsuficiente as error:
            unidad = actual.get("unidad_medida")
            raise DatosInvalidos(
                f"No se puede anular: esta entrada sumó {_cantidad_legible(actual['cantidad'], unidad)} "
                f"de {actual.get('producto_nombre') or 'este producto'}, pero hoy solo quedan "
                f"{_cantidad_legible(error.disponible, unidad)} en este lote porque ya salió una parte. "
                "Anula primero las salidas que vinieron después."
            ) from error

        return {
            "mensaje": "Movimiento anulado e inventario corregido",
            "movimiento": anulado,
            "stock_nuevo": stock_nuevo,
        }

    def cambiar_siembra(
        self, movimiento_id: int, usuario_id: str, siembra_id: Optional[int]
    ) -> Optional[MovimientoInventario]:
        """
        Cambia la siembra de una cosecha o una venta ya registrada (None = sin siembra).
        No toca el inventario: solo a qué cuenta pertenece el movimiento.
        """
        actual = self.obtener_movimiento_por_id(movimiento_id, usuario_id)
        if actual.get("anulado"):
            raise DatosInvalidos("Este movimiento está anulado; ya no se puede cambiar.")
        if not admite_siembra(actual["tipo_movimiento"], actual["motivo_movimiento"]):
            raise DatosInvalidos("Solo las cosechas y las ventas se anotan a una siembra.")
        nueva = self._resolver_siembra(
            usuario_id, actual["producto_id"], actual["tipo_movimiento"],
            actual["motivo_movimiento"], siembra_id, _fecha_de(actual.get("creado_en")),
        )
        return self.movimientos.actualizar_movimiento(
            movimiento_id=movimiento_id, siembra_id=nueva, actualizar_siembra=True,
        )

    LIMITE_MAXIMO_PAGINA = 200

    def buscar_movimientos(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        tipo: Optional[str] = None,
        por_clasificar: bool = False,
        limite: int = 50,
        cursor: Optional[str] = None,
        siembra_id: Optional[int] = None,
        incluir_anulados: bool = False,
    ) -> Dict[str, Any]:
        """Movimientos paginados del usuario, con filtros. Para la pantalla de Movimientos."""
        if not 1 <= limite <= self.LIMITE_MAXIMO_PAGINA:
            raise DatosInvalidos(f"El límite debe estar entre 1 y {self.LIMITE_MAXIMO_PAGINA}.")
        if tipo and tipo not in EFECTO_EN_STOCK:
            raise DatosInvalidos("El tipo debe ser ENTRADA o SALIDA.")
        if lote_id:
            self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        try:
            return self.movimientos.buscar_movimientos(
                usuario_id, lote_id=lote_id, tipo=tipo, por_clasificar=por_clasificar,
                limite=limite, cursor=cursor, siembra_id=siembra_id, incluir_anulados=incluir_anulados,
            )
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error

    def obtener_movimientos(self, usuario_id: Optional[str] = None) -> list:
        return self.movimientos.obtener_todos_los_movimientos(usuario_id)

    def obtener_movimiento_por_id(self, movimiento_id: int, usuario_id: Optional[str] = None) -> dict:
        movimiento = self.movimientos.obtener_movimiento_por_id(movimiento_id, usuario_id)
        if not movimiento:
            raise RecursoNoEncontrado("Movimiento de inventario no encontrado")
        return movimiento

    def obtener_movimientos_por_lote(self, lote_id: int, usuario_id: Optional[str] = None) -> List[dict]:
        self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)
        return self.movimientos.obtener_movimientos_por_lote(lote_id)

    def actualizar_motivo_movimiento(
        self,
        movimiento_id: int,
        motivo_movimiento: Optional[str] = None,
        detalles: Optional[dict] = None,
        usuario_id: Optional[str] = None,
        precio_unitario: Optional[float] = None,
    ):
        """
        Corrige el motivo (y el precio, si es una venta, compra o devolución).
        NO cambia el inventario: la cantidad ya se sumó o restó al registrar el movimiento.
        Ej.: una salida "por clasificar" pasa a VENTA a $3.000; o una venta pasa a
        MERMA y su precio se borra.
        La siembra sigue al motivo: si pasa a VENTA o COSECHA se busca su siembra;
        si deja de serlo, se suelta de la siembra.
        """
        actual = self.obtener_movimiento_por_id(movimiento_id, usuario_id)
        if actual.get("anulado"):
            raise DatosInvalidos("Este movimiento está anulado; ya no se puede corregir.")

        motivo = None
        if motivo_movimiento:
            try:
                motivo = MotivoMovimiento.desde_texto(motivo_movimiento).value
            except ValueError as error:
                raise DatosInvalidos(str(error)) from error

        motivo_final = motivo or actual["motivo_movimiento"]
        if precio_unitario is not None and precio_unitario < 0:
            raise DatosInvalidos("El precio no puede ser negativo.")

        if actual.get("fiado_id"):
            self._validar_cambio_de_venta_fiada(actual, motivo_final, precio_unitario, usuario_id)

        if MotivoMovimiento.admite_precio(motivo_final):
            actualizar_precio = precio_unitario is not None
            nuevo_precio = precio_unitario
        else:
            if precio_unitario is not None:
                raise DatosInvalidos("Solo las ventas, compras y devoluciones pueden tener precio.")
            actualizar_precio = actual.get("precio_unitario") is not None
            nuevo_precio = None

        actualizar_siembra, nueva_siembra = False, None
        if not admite_siembra(actual["tipo_movimiento"], motivo_final):
            actualizar_siembra = actual.get("siembra_id") is not None
        elif actual.get("siembra_id") is None and self.siembras is not None:
            dueno = usuario_id or actual.get("usuario_id")
            if dueno:
                nueva_siembra = self.siembras.inferir_para_movimiento(
                    dueno, actual["producto_id"], motivo_final,
                    _fecha_de(actual.get("creado_en")),
                )
                actualizar_siembra = nueva_siembra is not None

        return self.movimientos.actualizar_movimiento(
            movimiento_id=movimiento_id,
            motivo_movimiento=motivo,
            detalles=detalles,
            precio_unitario=nuevo_precio,
            actualizar_precio=actualizar_precio,
            siembra_id=nueva_siembra,
            actualizar_siembra=actualizar_siembra,
        )

    def _validar_cambio_de_venta_fiada(
        self, actual: dict, motivo_final: str, precio_unitario: Optional[float], usuario_id: Optional[str]
    ) -> None:
        """Una venta fiada sigue siendo venta, y su nuevo precio no puede quedar debajo de lo ya pagado."""
        if motivo_final != "VENTA":
            raise DatosInvalidos(
                "Esta venta es fiada y no se puede cambiar a otro motivo. Si no fue una venta, "
                "anúlala (primero sus abonos, si tiene)."
            )
        if precio_unitario is None or self.cuentas is None:
            return
        saldo = self.cuentas.saldo(actual["fiado_id"], usuario_id or actual.get("usuario_id"))
        if not saldo:
            return
        nuevo_total = saldo.total - (actual.get("valor_total") or 0) + actual["cantidad"] * precio_unitario
        try:
            validar_nuevo_total(nuevo_total, saldo.pagado)
        except FiadoConPagos as error:
            raise DatosInvalidos(str(error)) from error
