from dataclasses import asdict
from datetime import date
from typing import Any, Callable, Dict, List, Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.application.product_use_cases import ProductUseCases
from src.domain.siembras_entities import (
    EstadoSiembra,
    Siembra,
    SiembraCerrada,
    SiembraConRegistros,
    como_va,
    resumir_siembra,
)
from src.ports.outbound.product_repository_port import ProductRepositoryPort
from src.ports.outbound.siembra_repository_port import SiembraRepositoryPort

class SiembraUseCases:
    """
    Crear, cerrar y consultar siembras. Una siembra es un producto sembrado en una fecha,
    en un terreno (texto libre). No depende del lote: el lote es la repisa del inventario.
    El producto no cambia después de crearla: si se eligió mal, se borra (si está vacía)
    y se crea de nuevo.
    """

    def __init__(
        self,
        siembras: SiembraRepositoryPort,
        productos: ProductRepositoryPort,
        precios: Optional[Callable[[str], Dict[str, Any]]] = None,
    ):
        """precios: lo mismo que VisualUseCases.mis_productos(usuario_id) (las tarjetas de Panorama)."""
        self.siembras = siembras
        self.precios = precios
        self._productos = ProductUseCases(productos)

    def crear(
        self,
        usuario_id: str,
        producto_id: int,
        fecha_siembra: Optional[date] = None,
        terreno: Optional[str] = None,
        notas: Optional[str] = None,
    ) -> Siembra:
        self._productos.obtener_producto_por_id(producto_id, usuario_id)
        try:
            siembra = Siembra(
                id=None,
                usuario_id=usuario_id,
                producto_id=producto_id,
                fecha_siembra=fecha_siembra or date.today(),
                terreno=terreno,
                notas=notas,
            )
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return self.siembras.guardar(siembra)

    def listar(
        self,
        usuario_id: str,
        estado: Optional[str] = None,
        producto_id: Optional[int] = None,
    ) -> List[Siembra]:
        if estado:
            try:
                estado = EstadoSiembra.desde_texto(estado).value
            except ValueError as error:
                raise DatosInvalidos(str(error)) from error
        return self.siembras.listar(usuario_id, estado=estado, producto_id=producto_id)

    def obtener(self, siembra_id: int, usuario_id: str) -> Siembra:
        siembra = self.siembras.obtener(siembra_id, usuario_id)
        if not siembra:
            raise RecursoNoEncontrado("Siembra no encontrada")
        return siembra

    def actualizar(
        self,
        siembra_id: int,
        usuario_id: str,
        fecha_siembra: Optional[date] = None,
        notas: Optional[str] = None,
        terreno: Optional[str] = None,
    ) -> Siembra:
        """Corrige la fecha de siembra, el terreno o las notas. Un texto vacío borra el terreno o las notas."""
        actual = self.obtener(siembra_id, usuario_id)
        try:
            corregida = Siembra(**{
                **asdict(actual),
                "fecha_siembra": fecha_siembra or actual.fecha_siembra,
                "notas": notas if notas is not None else actual.notas,
                "terreno": terreno if terreno is not None else actual.terreno,
            })
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return self._guardar(corregida)

    def cerrar(self, siembra_id: int, usuario_id: str, fecha_cierre: Optional[date] = None) -> Siembra:
        """
        Cerrar = ya no recibe gastos posteriores al cierre ni cosechas.
        Sí recibe ventas: lo cosechado se puede vender después.
        """
        siembra = self.obtener(siembra_id, usuario_id)
        try:
            siembra.cerrar(fecha_cierre)
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return self._guardar(siembra)

    def reabrir(self, siembra_id: int, usuario_id: str) -> Siembra:
        siembra = self.obtener(siembra_id, usuario_id)
        try:
            siembra.reabrir()
        except ValueError as error:
            raise DatosInvalidos(str(error)) from error
        return self._guardar(siembra)

    def eliminar(self, siembra_id: int, usuario_id: str) -> None:
        """Solo una siembra vacía (creada por error). Una con registros se cierra, no se borra."""
        self.obtener(siembra_id, usuario_id)
        try:
            self.siembras.eliminar(siembra_id, usuario_id)
        except SiembraConRegistros as error:
            raise DatosInvalidos(
                "Esta siembra ya tiene gastos, cosechas o ventas, así que no se puede borrar. "
                "Si ya terminó, ciérrala."
            ) from error

    def siembra_para_gasto(
        self, siembra_id: Optional[int], usuario_id: str, fecha_gasto: Optional[date]
    ) -> Optional[Siembra]:
        """
        Para el caso de uso de gastos: valida que la siembra sea del usuario y que acepte
        un gasto de esa fecha. El gasto toma el producto de la siembra.
        """
        if siembra_id is None:
            return None
        siembra = self.obtener(siembra_id, usuario_id)
        try:
            siembra.validar_gasto(fecha_gasto)
        except SiembraCerrada as error:
            raise DatosInvalidos(str(error)) from error
        return siembra

    def detalle(self, siembra_id: int, usuario_id: str) -> Dict[str, Any]:
        """
        La siembra con sus registros y totales. Cada total se arma con los registros
        que se devuelven al lado, así la app puede mostrar de dónde sale cada cifra.
        """
        siembra = self.obtener(siembra_id, usuario_id)
        registros = self.siembras.registros(siembra_id, usuario_id)
        movimientos = registros["movimientos"]
        resumen = resumir_siembra(registros["gastos"], movimientos)
        stock, peso = self.siembras.stock_y_peso(siembra.producto_id, usuario_id)
        return {
            "siembra": siembra,
            "nombre": siembra.nombre,
            "resumen": asdict(resumen),
            "como_va": como_va(resumen, siembra.producto_unidad, stock, peso, self._precio(usuario_id, siembra)),
            "gastos": registros["gastos"],
            "cosechas": [m for m in movimientos if m["motivo_movimiento"] == "COSECHA"],
            "ventas": [m for m in movimientos if m["motivo_movimiento"] == "VENTA"],
        }

    def _precio(self, usuario_id: str, siembra: Siembra) -> Optional[dict]:
        """El precio de la central del campesino para el producto de la siembra; None si no hay o falla."""
        if self.precios is None or not siembra.producto_nombre:
            return None
        try:
            panorama = self.precios(usuario_id)
        except Exception:
            return None
        nombre = siembra.producto_nombre.strip().lower()
        tarjeta = next((t for t in panorama.get("productos", []) if t["producto"].strip().lower() == nombre), None)
        historia = [h for h in (tarjeta or {}).get("historia") or [] if h.get("precio")]
        if not tarjeta or not historia:
            return None
        referencia = tarjeta.get("referencia") or {}
        lugar = referencia.get("nombre") if tarjeta.get("alcance") in ("cercana", "otra_central") else panorama.get("mercado")
        return {"precio_kg": historia[-1]["precio"], "semana": historia[-1]["semana"], "lugar": lugar}

    def _guardar(self, siembra: Siembra) -> Siembra:
        guardada = self.siembras.actualizar(siembra)
        if not guardada:
            raise RecursoNoEncontrado("Siembra no encontrada")
        return guardada
