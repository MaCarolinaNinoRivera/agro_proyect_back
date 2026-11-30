from typing import Any, Dict, List, Optional

from src.application.errors import Conflicto, DatosInvalidos, OperacionFallida, RecursoNoEncontrado
from src.domain.inventory_entities import Producto
from src.ports.outbound.product_repository_port import ProductRepositoryPort

class ProductUseCases:
    """Catálogo de productos de cada usuario."""

    def __init__(self, productos: ProductRepositoryPort):
        self.productos = productos

    def _validar_nombre_libre(self, nombre: str, usuario_id: Optional[str], excepto_id: Optional[int] = None) -> None:
        existente = self.productos.obtener_producto_por_nombre(nombre, usuario_id)
        if existente and existente.id != excepto_id:
            raise Conflicto(f"Ya tienes un producto llamado '{existente.nombre}'.")

    def crear_producto(
        self,
        nombre: str,
        categoria: str,
        unidad_medida: str,
        descripcion: Optional[str] = None,
        usuario_id: Optional[str] = None,
        peso_promedio_kg: Optional[float] = None,
    ) -> Dict[str, Any]:
        self._validar_nombre_libre(nombre, usuario_id)
        producto = Producto(
            id=None,
            nombre=nombre,
            categoria=categoria,
            unidad_medida=unidad_medida,
            descripcion=descripcion,
            usuario_id=usuario_id,
            peso_promedio_kg=peso_promedio_kg,
        )
        return {"mensaje": "Producto creado con éxito", "producto": self.productos.guardar_producto(producto)}

    def obtener_productos(self, usuario_id: Optional[str] = None) -> List[Producto]:
        return self.productos.obtener_todos_los_productos(usuario_id)

    def obtener_producto_por_id(self, producto_id: int, usuario_id: Optional[str] = None) -> Producto:
        producto = self.productos.obtener_producto_por_id(producto_id, usuario_id)
        if not producto:
            raise RecursoNoEncontrado("Producto no encontrado")
        return producto

    def actualizar_producto(
        self,
        producto_id: int,
        nombre: str,
        categoria: str,
        unidad_medida: str,
        descripcion: Optional[str],
        usuario_id: Optional[str] = None,
        peso_promedio_kg: Optional[float] = None,
    ) -> Producto:
        existente = self.obtener_producto_por_id(producto_id, usuario_id)
        self._validar_nombre_libre(nombre, existente.usuario_id, excepto_id=producto_id)

        producto = Producto(
            id=producto_id,
            nombre=nombre,
            categoria=categoria,
            unidad_medida=unidad_medida,
            descripcion=descripcion,
            usuario_id=existente.usuario_id,
            peso_promedio_kg=peso_promedio_kg,
        )
        actualizado = self.productos.actualizar_producto(producto)
        if not actualizado:
            raise OperacionFallida("No se pudo actualizar el producto")
        return actualizado

    def fusionar_productos(self, origen_id: int, destino_id: int, usuario_id: str) -> dict:
        """
        Corrige un producto mal identificado (ej. la IA vio "pimentón verde" y era
        "pepino de guiso"): todo lo del origen pasa al destino y el origen se elimina.
        """
        if origen_id == destino_id:
            raise DatosInvalidos("Elige un producto distinto al que quieres corregir.")
        origen = self.obtener_producto_por_id(origen_id, usuario_id)
        destino = self.obtener_producto_por_id(destino_id, usuario_id)
        if (origen.unidad_medida or "").lower() != (destino.unidad_medida or "").lower():
            raise DatosInvalidos(
                f"'{origen.nombre}' se mide en {origen.unidad_medida} y '{destino.nombre}' en "
                f"{destino.unidad_medida}. Iguala la unidad antes de unirlos, para no mezclar cantidades."
            )

        resumen = self.productos.fusionar_productos(origen_id, destino_id, usuario_id)
        if not resumen:
            raise OperacionFallida("No se pudo corregir el producto.")
        return {"mensaje": f"Listo: todo lo de '{resumen['origen']}' ahora es '{resumen['destino']}'.", **resumen}

    def eliminar_producto(self, producto_id: int, usuario_id: Optional[str] = None) -> dict:
        self.obtener_producto_por_id(producto_id, usuario_id)
        if not self.productos.eliminar_producto(producto_id, usuario_id):
            raise OperacionFallida("No se pudo eliminar el producto")
        return {"mensaje": "Producto eliminado con éxito"}
