from dataclasses import asdict
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Any, Dict, List, Optional

from src.application.errors import Conflicto, DatosInvalidos, OperacionFallida, RecursoNoEncontrado
from src.domain.anulacion import YaAnulado, validar_motivo_anulacion
from src.domain.cuentas_entities import FiadoConPagos, FiadoNuevo, SentidoFiado, validar_nuevo_total
from src.domain.costos_entities import (
    CategoriaGasto,
    Gasto,
    Insumo,
    InsumoReceta,
    RecetaCultivo,
    calcular_plan_siembra,
)
from src.domain.siembras_entities import SiembraCerrada, nombre_de_siembra
from src.ports.outbound.batch_repository_port import BatchRepositoryPort
from src.ports.outbound.cuentas_repository_port import CuentasRepositoryPort
from src.ports.outbound.costos_repository_ports import (
    GastoRepositoryPort,
    InsumoRepositoryPort,
    RecetaRepositoryPort,
)
from src.ports.outbound.product_repository_port import ProductRepositoryPort
from src.ports.outbound.siembra_repository_port import SiembraRepositoryPort

def _repartir(total: Decimal, partes: int) -> List[Decimal]:
    """Reparte en partes con 2 decimales; la última absorbe el redondeo (1 → 0,33 + 0,33 + 0,34)."""
    base = (total / partes).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return [base] * (partes - 1) + [total - base * (partes - 1)]

def _crear(entidad_cls, **datos):
    """Construye una entidad convirtiendo sus reglas (ValueError) en error 400."""
    try:
        return entidad_cls(**datos)
    except ValueError as error:
        raise DatosInvalidos(str(error)) from error

def _sin_repetir(ids) -> list:
    return list(dict.fromkeys(i for i in (ids or []) if i is not None))

class InsumoUseCases:
    def __init__(self, insumos: InsumoRepositoryPort):
        self.insumos = insumos

    def listar(self, usuario_id: str, incluir_inactivos: bool = False) -> List[Insumo]:
        return self.insumos.listar(usuario_id, incluir_inactivos)

    def obtener(self, insumo_id: int, usuario_id: str) -> Insumo:
        insumo = self.insumos.obtener(insumo_id, usuario_id)
        if not insumo:
            raise RecursoNoEncontrado("Insumo no encontrado.")
        return insumo

    def crear(self, usuario_id: str, **datos) -> Insumo:
        insumo = _crear(Insumo, id=None, usuario_id=usuario_id, **datos)
        self._validar_nombre_libre(insumo.nombre, usuario_id)
        return self.insumos.guardar(insumo)

    def actualizar(self, insumo_id: int, usuario_id: str, **datos) -> Insumo:
        actual = self.obtener(insumo_id, usuario_id)
        if datos.get("ultimo_precio_unitario") is None:
            datos["ultimo_precio_unitario"] = actual.ultimo_precio_unitario
        insumo = _crear(
            Insumo,
            id=insumo_id,
            usuario_id=usuario_id,
            activo=datos.pop("activo", actual.activo),
            **datos,
        )
        self._validar_nombre_libre(insumo.nombre, usuario_id, excepto_id=insumo_id)
        actualizado = self.insumos.actualizar(insumo)
        if not actualizado:
            raise OperacionFallida("No se pudo actualizar el insumo.")
        return actualizado

    def desactivar(self, insumo_id: int, usuario_id: str) -> dict:
        self.obtener(insumo_id, usuario_id)
        self.insumos.desactivar(insumo_id, usuario_id)
        return {"mensaje": "Insumo desactivado. Sus gastos y recetas se conservan."}

    def _validar_nombre_libre(self, nombre: str, usuario_id: str, excepto_id: Optional[int] = None) -> None:
        existente = self.insumos.obtener_por_nombre(nombre, usuario_id)
        if existente and existente.id != excepto_id:
            raise Conflicto(f"Ya tienes un insumo llamado '{existente.nombre}'.")

class GastoUseCases:
    """
    Gastos de la finca y de la casa. Un gasto se anota a una siembra (toma su producto),
    queda como gasto general de la finca, o es un gasto de la casa, que no cuenta en
    ningún costo. Los gastos no se borran: se anulan.
    """

    def __init__(
        self,
        gastos: GastoRepositoryPort,
        insumos: InsumoRepositoryPort,
        productos: ProductRepositoryPort,
        lotes: BatchRepositoryPort,
        siembras: Optional[SiembraRepositoryPort] = None,
        cuentas: Optional[CuentasRepositoryPort] = None,
    ):
        self.gastos = gastos
        self.insumos = insumos
        self.productos = productos
        self.lotes = lotes
        self.siembras = siembras
        self.cuentas = cuentas

    def listar(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        producto_id: Optional[int] = None,
        desde: Optional[date] = None,
        hasta: Optional[date] = None,
        siembra_id: Optional[int] = None,
        incluir_anulados: bool = False,
    ) -> List[dict]:
        self._validar_rango(desde, hasta)
        gastos = self.gastos.listar(
            usuario_id, lote_id, producto_id, desde, hasta,
            siembra_id=siembra_id, incluir_anulados=incluir_anulados,
        )
        for g in gastos:
            g["siembra_nombre"] = (
                nombre_de_siembra(g.get("producto_nombre"), g.get("siembra_terreno"), g["siembra_fecha"])
                if g.get("siembra_id") and g.get("siembra_fecha") else None
            )
        return gastos

    def sin_siembra(self, usuario_id: str, producto_id: int) -> List[dict]:
        """
        Gastos vigentes de un producto que no están en ninguna siembra: casi siempre se anotaron
        antes de crearla. La app los ofrece para "Anotar a esta siembra".
        """
        return [
            g for g in self.listar(usuario_id, producto_id=producto_id)
            if g.get("siembra_id") is None and g["categoria"] != CategoriaGasto.CASA
        ]

    def anotar_a_siembra(self, usuario_id: str, siembra_id: int, gasto_ids: List[int]) -> Dict[str, Any]:
        """
        Anota gastos ya registrados a una siembra, sin escribirlos de nuevo.
        Valida todos antes de cambiar alguno: o se anotan todos, o ninguno.
        """
        if self.siembras is None:
            raise DatosInvalidos("Las siembras no están disponibles.")
        siembra = self.siembras.obtener(siembra_id, usuario_id)
        if not siembra:
            raise RecursoNoEncontrado("Siembra no encontrada.")
        ids = _sin_repetir(gasto_ids)
        if not ids:
            raise DatosInvalidos("Elige al menos un gasto.")

        gastos = []
        for gasto_id in ids:
            gasto = self.obtener(gasto_id, usuario_id)
            if gasto.anulado:
                raise DatosInvalidos("Uno de los gastos está anulado; ya no se puede anotar.")
            if gasto.es_de_la_casa:
                raise DatosInvalidos("Los gastos de la casa no se anotan a una siembra.")
            if gasto.siembra_id not in (None, siembra.id):
                raise DatosInvalidos("Uno de los gastos ya está en otra siembra. Cámbialo desde Gastos.")
            if gasto.producto_id not in (None, siembra.producto_id):
                raise DatosInvalidos(f"Uno de los gastos es de otro producto, no de {siembra.nombre}.")
            try:
                siembra.validar_gasto(gasto.fecha)
            except SiembraCerrada as error:
                raise DatosInvalidos(str(error)) from error
            gastos.append(gasto)

        for gasto in gastos:
            gasto.siembra_id, gasto.producto_id = siembra.id, siembra.producto_id
            if not self.gastos.actualizar(gasto):
                raise OperacionFallida("No se pudo anotar uno de los gastos.")
        n = len(gastos)
        return {
            "mensaje": f"{n} {'gasto anotado' if n == 1 else 'gastos anotados'} a {siembra.nombre}.",
            "anotados": n,
        }

    def resumen(
        self,
        usuario_id: str,
        lote_id: Optional[int] = None,
        producto_id: Optional[int] = None,
        desde: Optional[date] = None,
        hasta: Optional[date] = None,
        siembra_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Total gastado en la finca y su reparto por categoría. Los gastos de la casa
        van aparte (gastos_casa): no son costo de producción, pero el campesino debe verlos.
        """
        self._validar_rango(desde, hasta)
        categorias = self.gastos.resumen(
            usuario_id, lote_id, producto_id, desde, hasta,
            siembra_id=siembra_id, incluir_casa=True,
        )
        casa = next((c for c in categorias if c["categoria"] == CategoriaGasto.CASA), None)
        finca = [c for c in categorias if c is not casa]
        total = round(sum(c["total"] for c in finca), 2)
        for c in finca:
            c["porcentaje"] = round(c["total"] / total * 100, 1) if total else 0.0
        return {
            "total": total,
            "por_categoria": finca,
            "gastos_casa": round(casa["total"], 2) if casa else 0.0,
        }

    def obtener(self, gasto_id: int, usuario_id: str) -> Gasto:
        gasto = self.gastos.obtener(gasto_id, usuario_id)
        if not gasto:
            raise RecursoNoEncontrado("Gasto no encontrado.")
        return gasto

    def registrar(
        self,
        usuario_id: str,
        producto_ids: Optional[List[int]] = None,
        siembra_ids: Optional[List[int]] = None,
        fiado: Optional[dict] = None,
        **datos,
    ):
        """
        Un gasto. Con varias siembras (siembra_ids) o varios productos (producto_ids), la
        CANTIDAD se reparte y se crea un gasto por cada una: un bulto de abono de $85.000 para
        3 siembras queda en 0,33 + 0,33 + 0,34 bultos. El precio por unidad no cambia (así el
        último precio del insumo sigue siendo el real) y la suma da exactamente el total.
        Cada gasto anotado a una siembra toma el producto de esa siembra.
        Con fiado ({persona, pagado_ahora, fecha_limite}) es "quedé debiendo": todos los
        gastos (y el fiado) se guardan en una sola transacción.
        """
        siembras = _sin_repetir([datos.pop("siembra_id", None), *(siembra_ids or [])])
        productos = _sin_repetir(producto_ids)
        if siembras and productos:
            raise DatosInvalidos("Anota el gasto a siembras o a productos, no a los dos.")

        if siembras:
            destinos = [self._destino_siembra(sid, usuario_id, datos.get("fecha")) for sid in siembras]
            que = "siembras"
        else:
            destinos = [{"producto_id": pid} for pid in productos]
            que = "productos"

        if len(destinos) <= 1:
            gasto = _crear(Gasto, id=None, usuario_id=usuario_id, **{**datos, **(destinos[0] if destinos else {})})
            self._validar_referencias(gasto)
            fiado_nuevo, persona_id = self._preparar_fiado(usuario_id, [gasto], fiado)
            return self.gastos.guardar_varios([gasto], fiado_nuevo, persona_id)[0]

        partes = _repartir(Decimal(str(datos.get("cantidad") or 1)), len(destinos))
        if min(partes) <= 0:
            raise DatosInvalidos(f"La cantidad es muy pequeña para repartirla entre {len(destinos)} {que}.")
        nota = f"repartido entre {len(destinos)} {que}"
        concepto = (datos.get("concepto") or "").strip()
        concepto = f"{concepto} · {nota}"[:200] if concepto else nota.capitalize()

        gastos = [
            _crear(Gasto, id=None, usuario_id=usuario_id,
                   **{**datos, **destino, "cantidad": float(parte), "concepto": concepto})
            for destino, parte in zip(destinos, partes)
        ]
        for gasto in gastos:
            self._validar_referencias(gasto)
        fiado_nuevo, persona_id = self._preparar_fiado(usuario_id, gastos, fiado)
        return self.gastos.guardar_varios(gastos, fiado_nuevo, persona_id)

    def _preparar_fiado(
        self, usuario_id: str, gastos: List[Gasto], fiado: Optional[dict]
    ) -> tuple[Optional[FiadoNuevo], Optional[int]]:
        if not fiado:
            return None, None
        if self.cuentas is None:
            raise DatosInvalidos("El fiado no está disponible.")
        try:
            nuevo = FiadoNuevo(
                usuario_id=usuario_id,
                sentido=SentidoFiado.DEBO.value,
                persona_nombre=fiado.get("persona"),
                total=sum(g.cantidad * g.precio_unitario for g in gastos),
                pagado_ahora=fiado.get("pagado_ahora") or 0,
                fecha=gastos[0].fecha or date.today(),
                fecha_limite=fiado.get("fecha_limite"),
                nota=fiado.get("nota"),
            )
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return nuevo, self.cuentas.persona(usuario_id, nuevo.persona_nombre).id

    def actualizar(self, gasto_id: int, usuario_id: str, **datos) -> Gasto:
        """
        Reemplaza el gasto completo. Sin siembra_id, el gasto queda sin siembra.
        Al editar no se reparte: un gasto va a una sola siembra.
        """
        actual = self.obtener(gasto_id, usuario_id)
        if actual.anulado:
            raise DatosInvalidos("Este gasto está anulado; ya no se puede editar.")
        datos.pop("producto_ids", None)
        if datos.pop("fiado", None):
            raise DatosInvalidos(
                "Un gasto ya registrado no se vuelve fiado al editarlo: anúlalo y regístralo de nuevo "
                "con «quedé debiendo»."
            )
        varias = _sin_repetir(datos.pop("siembra_ids", None))
        if len(varias) > 1:
            raise DatosInvalidos("Al editar, un gasto va a una sola siembra.")
        siembra_id = datos.pop("siembra_id", None) or (varias[0] if varias else None)
        if siembra_id is not None:
            datos.update(self._destino_siembra(siembra_id, usuario_id, datos.get("fecha") or actual.fecha))
        gasto = _crear(Gasto, id=gasto_id, usuario_id=usuario_id, **datos)
        self._validar_referencias(gasto)
        if actual.fiado_id and self.cuentas is not None:
            saldo = self.cuentas.saldo(actual.fiado_id, usuario_id)
            if saldo:
                nuevo_total = saldo.total - (actual.valor_total or 0) + gasto.cantidad * gasto.precio_unitario
                try:
                    validar_nuevo_total(nuevo_total, saldo.pagado)
                except FiadoConPagos as error:
                    raise DatosInvalidos(str(error)) from error
        actualizado = self.gastos.actualizar(gasto)
        if not actualizado:
            raise OperacionFallida("No se pudo actualizar el gasto.")
        return actualizado

    def anular(self, gasto_id: int, usuario_id: str, motivo: str) -> Gasto:
        """Anular en vez de borrar: deja de contar en todo y queda quién, cuándo y por qué."""
        actual = self.obtener(gasto_id, usuario_id)
        if actual.anulado:
            raise DatosInvalidos("Este gasto ya estaba anulado.")
        try:
            motivo = validar_motivo_anulacion(motivo)
            anulado = self.gastos.anular(gasto_id, usuario_id, motivo)
        except (ValueError, YaAnulado, FiadoConPagos) as error:
            raise DatosInvalidos(str(error)) from error
        if not anulado:
            raise RecursoNoEncontrado("Gasto no encontrado.")
        return anulado

    def eliminar(self, gasto_id: int, usuario_id: str) -> dict:
        """
        OBSOLETO: queda solo mientras el front pasa a 'anular'. Ya no borra: anula con un
        motivo genérico. Quitarlo cuando la ruta DELETE deje de usarse.
        """
        self.anular(gasto_id, usuario_id, "Eliminado desde la app, sin motivo")
        return {"mensaje": "Gasto anulado."}

    def _destino_siembra(self, siembra_id: int, usuario_id: str, fecha_gasto) -> dict:
        """La siembra debe ser del usuario y aceptar un gasto de esa fecha; de ella sale el producto."""
        if self.siembras is None:
            raise DatosInvalidos("Las siembras no están disponibles.")
        siembra = self.siembras.obtener(siembra_id, usuario_id)
        if not siembra:
            raise RecursoNoEncontrado("Siembra no encontrada.")
        try:
            siembra.validar_gasto(fecha_gasto)
        except SiembraCerrada as error:
            raise DatosInvalidos(str(error)) from error
        return {"siembra_id": siembra.id, "producto_id": siembra.producto_id}

    def _validar_referencias(self, gasto: Gasto) -> None:
        """El lote, el producto y el insumo deben ser del mismo usuario."""
        if gasto.lote_id is not None and not self.lotes.obtener_lote_finca_por_id(gasto.lote_id, gasto.usuario_id):
            raise RecursoNoEncontrado("Lote de finca no encontrado.")
        if gasto.producto_id is not None and not self.productos.obtener_producto_por_id(
            gasto.producto_id, gasto.usuario_id
        ):
            raise RecursoNoEncontrado("Producto no encontrado.")
        if gasto.insumo_id is not None:
            if not self.insumos.obtener(gasto.insumo_id, gasto.usuario_id):
                raise RecursoNoEncontrado("Insumo no encontrado.")
        elif gasto.categoria == CategoriaGasto.INSUMO and not gasto.concepto:
            raise DatosInvalidos("Elige el insumo que compraste.")

    @staticmethod
    def _validar_rango(desde: Optional[date], hasta: Optional[date]) -> None:
        if desde and hasta and desde > hasta:
            raise DatosInvalidos("La fecha inicial no puede ser posterior a la final.")

class RecetaUseCases:
    def __init__(
        self,
        recetas: RecetaRepositoryPort,
        insumos: InsumoRepositoryPort,
        productos: ProductRepositoryPort,
    ):
        self.recetas = recetas
        self.insumos = insumos
        self.productos = productos

    def obtener(self, producto_id: int, usuario_id: str) -> RecetaCultivo:
        self._validar_producto(producto_id, usuario_id)
        receta = self.recetas.obtener_por_producto(producto_id, usuario_id)
        if not receta:
            raise RecursoNoEncontrado("Este producto todavía no tiene receta de cultivo.")
        return receta

    def guardar(self, producto_id: int, usuario_id: str, insumos: List[dict], **datos) -> RecetaCultivo:
        """Crea o reemplaza la receta completa del producto."""
        self._validar_producto(producto_id, usuario_id)

        lineas = [_crear(InsumoReceta, **linea) for linea in insumos]
        for linea in lineas:
            insumo = self.insumos.obtener(linea.insumo_id, usuario_id)
            if not insumo:
                raise RecursoNoEncontrado(f"Insumo {linea.insumo_id} no encontrado.")
            if not insumo.acepta_unidad(linea.unidad):
                unidades = " o ".join(filter(None, [insumo.unidad_medida, insumo.unidad_contenido]))
                raise DatosInvalidos(
                    f"'{insumo.nombre}' se mide en {unidades}, no en '{linea.unidad}'."
                )

        receta = _crear(
            RecetaCultivo,
            id=None,
            usuario_id=usuario_id,
            producto_id=producto_id,
            insumos=lineas,
            **datos,
        )
        return self.recetas.guardar(receta)

    def eliminar(self, producto_id: int, usuario_id: str) -> dict:
        self.obtener(producto_id, usuario_id)
        self.recetas.eliminar_por_producto(producto_id, usuario_id)
        return {"mensaje": "Receta eliminada."}

    def plan_de_siembra(self, producto_id: int, usuario_id: str, unidades: float) -> Dict[str, Any]:
        """Qué comprar, cuánto cuesta y cuánto se producirá al sembrar 'unidades'."""
        receta = self.obtener(producto_id, usuario_id)
        if not receta.insumos:
            raise DatosInvalidos("La receta no tiene insumos. Agrega qué necesita el cultivo.")
        try:
            plan = calcular_plan_siembra(receta, unidades)
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error

        producto = self.productos.obtener_producto_por_id(producto_id, usuario_id)
        resultado = asdict(plan)
        resultado["producto_nombre"] = producto.nombre if producto else None
        resultado["producto_unidad"] = producto.unidad_medida if producto else None
        resultado["insumos_sin_precio"] = [c.insumo for c in plan.compras if c.costo is None]
        return resultado

    def _validar_producto(self, producto_id: int, usuario_id: str) -> None:
        if not self.productos.obtener_producto_por_id(producto_id, usuario_id):
            raise RecursoNoEncontrado("Producto no encontrado.")
