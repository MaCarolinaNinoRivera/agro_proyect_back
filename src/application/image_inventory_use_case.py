import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from src.application.batch_use_cases import BatchUseCases
from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.application.vision_telemetry import RegistroConsumo, registrar_consumo_vision
from src.core.logger import logger
from src.core.timing import log_time
from src.core.settings import get_config
from src.domain.inventory_entities import InventarioActual, MovimientoInventario, Producto
from src.ports.outbound.batch_repository_port import BatchRepositoryPort
from src.ports.outbound.detection_history_repository_port import DetectionHistoryRepositoryPort
from src.ports.outbound.movement_repository_port import MovementRepositoryPort
from src.ports.outbound.product_repository_port import ProductRepositoryPort
from src.ports.outbound.stock_repository_port import StockRepositoryPort
from src.ports.outbound.vision_model_port import VisionModelPort

_config = get_config()
UMBRAL_MINIMO_INICIAL = float(getattr(_config, "UMBRAL_MINIMO_INICIAL", 1.0))
DESCRIPCION_CREADO_POR_FOTO = "Creado automáticamente mediante análisis de imagen por IA"
UNIDADES_QUE_SE_CUENTAN = {"", "unidad", "unidades", "und", "un", "u"}

def se_cuenta_por_unidad(producto: Producto) -> bool:
    """
    La foto cuenta cuántas veces aparece un producto. Eso es una cantidad solo si el producto
    se mide por unidad (piñas, aguacates). En kg, arroba, bulto o canastilla, 3 papas en la
    foto no son 3 kg: la foto confirma que está, pero no cambia su cantidad.
    """
    return (producto.unidad_medida or "").strip().lower() in UNIDADES_QUE_SE_CUENTAN

def es_de_foto(producto: Producto) -> bool:
    """Lo creó la foto y el campesino todavía no lo ha confirmado en Productos."""
    return (producto.descripcion or "").strip() == DESCRIPCION_CREADO_POR_FOTO

@contextmanager
def archivo_temporal(file_obj, filename: str) -> Iterator[str]:
    """
    Guarda la imagen subida en un archivo temporal con nombre único
    (dos usuarios que suben "foto.jpg" a la vez ya no se pisan) y lo borra al final.
    """
    extension = os.path.splitext(filename or "")[1] or ".jpg"
    descriptor, ruta = tempfile.mkstemp(prefix="agro_", suffix=extension)
    try:
        with os.fdopen(descriptor, "wb") as destino:
            shutil.copyfileobj(file_obj, destino)
        yield ruta
    finally:
        if os.path.exists(ruta):
            os.remove(ruta)

class ImageInventoryUseCase:
    def __init__(
        self,
        productos: ProductRepositoryPort,
        lotes: BatchRepositoryPort,
        stock: StockRepositoryPort,
        movimientos: MovementRepositoryPort,
        historial: DetectionHistoryRepositoryPort,
        modelo_vision: VisionModelPort,
        consumo: Optional[RegistroConsumo] = None,
    ):
        self.productos = productos
        self._lotes = BatchUseCases(lotes)
        self.stock = stock
        self.movimientos = movimientos
        self.historial = historial
        self.modelo = modelo_vision
        self.consumo = consumo

    @log_time
    def procesar_imagen(self, file_obj, filename: str, lote_id: int, usuario_id: str) -> Dict[str, Any]:
        inicio = time.time()

        logger.info(f"Validando que el lote {lote_id} pertenezca al usuario")
        self._lotes.obtener_lote_finca_por_id(lote_id, usuario_id)

        with archivo_temporal(file_obj, filename) as ruta:
            logger.info("Enviando imagen al modelo de visión artificial...")
            detecciones = self.modelo.detectar_objetos(ruta)
        logger.info(f"Detección finalizada. Objetos encontrados: {len(detecciones)}")

        conteo = self._contar_por_producto(detecciones)
        resultado = {
            "total_objetos_detectados": len(detecciones),
            "conteo_agrupado": conteo,
            "detalle_detecciones": detecciones,
        }

        proveedor = getattr(self.modelo, "provider", "desconocido")
        nombre_modelo = str(getattr(self.modelo, "model_name", None) or proveedor)[:50]

        historial_id = self.historial.guardar_historial_deteccion(
            lote_id=lote_id,
            usuario_id=usuario_id,
            imagen_url=filename,
            metadata=resultado,
            modelo_origen=nombre_modelo,
        )

        logger.info("Iniciando sincronización y reconciliación de inventario...")
        inventario_anterior = {
            inv.producto_id: inv for inv in self.stock.obtener_inventario_por_lote(lote_id)
        }
        procesados, productos = self._sincronizar_detectados(
            conteo, inventario_anterior, lote_id, usuario_id, historial_id
        )
        no_vistos = self._no_vistos(inventario_anterior, procesados, usuario_id)

        self._registrar_consumo(
            proveedor, nombre_modelo, lote_id, filename, len(detecciones), time.time() - inicio, usuario_id
        )

        logger.info("Proceso de imagen y actualización completado con éxito.")
        return {
            "lote_id": lote_id,
            "historial_id": historial_id,
            **resultado,
            "productos": productos,
            "no_vistos": no_vistos,
            "mensaje": self._mensaje(productos),
        }

    @staticmethod
    def _mensaje(productos: List[dict]) -> str:
        if not productos:
            return "La foto no mostró productos. Tus cantidades no cambiaron."
        nuevos = sum(1 for p in productos if p["estado"] in ("nuevo", "agregado"))
        partes = ["Foto analizada. Tus cantidades registradas no cambiaron."]
        if nuevos:
            partes.append(
                f"{nuevos} producto{'s' if nuevos > 1 else ''} nuevo{'s' if nuevos > 1 else ''} en este lote: "
                "confirma cómo se mide y cuánto hay de verdad."
            )
        return " ".join(partes)

    def corregir_detecciones(self, historial_id: int, usuario_id: str, correcciones: List[dict]) -> Dict[str, Any]:
        """
        Aplica las correcciones del usuario a un análisis ya hecho.

        correcciones: [{"indice": 3, "producto": "durazno"}, {"indice": 7, "producto": None}]
          - producto con nombre → ese grupo era otro producto
          - producto None       → no era un producto (papel, forro, bolsa…)

        El stock se ajusta solo en la DIFERENCIA que produce la corrección (si la IA vio 1 grupo de
        mango y era durazno: mango −1, durazno +1), así no se pierden movimientos hechos después
        del análisis. Lo que la IA dijo y lo que corrigió el usuario queda guardado en el historial.
        Los productos que se miden por peso no cambian su cantidad (ver se_cuenta_por_unidad).
        """
        if not correcciones:
            raise DatosInvalidos("No hay correcciones para aplicar.")
        historial = self.historial.obtener_historial(historial_id, usuario_id)
        if not historial:
            raise RecursoNoEncontrado("No encontramos ese análisis entre los tuyos.")

        metadata = historial["metadata"] or {}
        detecciones: List[dict] = metadata.get("detalle_detecciones") or []
        lote_id = historial["lote_id"]
        antes = self._conteo_vigente(detecciones)

        aplicadas = []
        for c in correcciones:
            indice = c.get("indice")
            if not isinstance(indice, int) or not 0 <= indice < len(detecciones):
                raise DatosInvalidos(f"La detección n.º {indice} no existe en este análisis.")
            det = detecciones[indice]
            anterior = self._nombre_vigente(det)
            det.setdefault("objeto_ia", det.get("objeto_espanol") or det.get("objeto"))
            nuevo = " ".join(str(c.get("producto") or "").strip().lower().split()) or None

            if nuevo is None:
                det["descartada"] = True
            else:
                det["descartada"] = False
                det["objeto"] = nuevo
                if "objeto_espanol" in det:
                    det["objeto_espanol"] = nuevo
            det["corregido"] = (det["descartada"] or nuevo != det["objeto_ia"])
            aplicadas.append({"indice": indice, "de": anterior, "a": nuevo})

        despues = self._conteo_vigente(detecciones)
        cambios = self._aplicar_correccion(antes, despues, aplicadas, lote_id, usuario_id, historial_id)

        metadata["detalle_detecciones"] = detecciones
        metadata["conteo_agrupado"] = despues
        metadata["total_objetos_detectados"] = sum(despues.values())
        metadata.setdefault("correcciones", []).append({
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "cambios": aplicadas,
        })
        self.historial.actualizar_metadata(historial_id, metadata)
        logger.info(f"✏️ Análisis {historial_id}: {len(aplicadas)} correcciones del usuario, {len(cambios)} productos ajustados")

        return {
            "lote_id": lote_id,
            "historial_id": historial_id,
            "total_objetos_detectados": metadata["total_objetos_detectados"],
            "conteo_agrupado": despues,
            "detalle_detecciones": detecciones,
            "cambios_stock": cambios,
            "mensaje": self._mensaje_correccion(cambios),
        }

    @staticmethod
    def _mensaje_correccion(cambios: List[dict]) -> str:
        partes = ["Correcciones guardadas."]
        renombrados = [c for c in cambios if c["accion"] == "renombrado"]
        eliminados = [c for c in cambios if c["accion"] == "eliminado"]
        if renombrados:
            partes.append("Cambiamos el nombre de " + ", ".join(f"«{c['producto']}» a «{c['a']}»" for c in renombrados) + ".")
        if eliminados:
            partes.append(
                "Quitamos " + ", ".join(f"«{c['producto']}»" for c in eliminados)
                + " de tus productos: la foto lo había creado por error."
            )
        return " ".join(partes)

    @staticmethod
    def _nombre_vigente(det: dict) -> Optional[str]:
        return None if det.get("descartada") else (det.get("objeto_espanol") or det.get("objeto"))

    @classmethod
    def _conteo_vigente(cls, detecciones: List[dict]) -> Dict[str, int]:
        conteo: Dict[str, int] = {}
        for det in detecciones:
            nombre = cls._nombre_vigente(det)
            if nombre:
                conteo[nombre] = conteo.get(nombre, 0) + 1
        return conteo

    def _aplicar_correccion(
        self, antes: Dict[str, int], despues: Dict[str, int], aplicadas: List[dict],
        lote_id: int, usuario_id: str, historial_id: int,
    ) -> List[dict]:
        """
        Después de que el campesino corrige lo que vio la IA:
        1. Lo que la foto inventó y ya no tiene detecciones (guatila, que era pepino):
           - si todo pasó a un solo nombre que todavía no existe, se renombra (conserva todo);
           - si no, se elimina: la foto lo creó por error y no tiene nada más.
           Un producto real del campesino no se toca: la foto no mueve sus cantidades.
        2. Lo que ahora se ve: si es nuevo en el lote, se inicializa como cualquier foto;
           si lo creó la foto y se cuenta por unidad, su conteo pasa a lo que se ve ahora.
        """
        cambios: List[dict] = []
        afectados: List[int] = []
        inventario = {inv.producto_id: inv for inv in self.stock.obtener_inventario_por_lote(lote_id)}

        for nombre in [n for n in antes if despues.get(n, 0) == 0]:
            producto = self.productos.obtener_producto_por_nombre(nombre, usuario_id)
            if not producto or not es_de_foto(producto):
                continue
            destinos = {c["a"] for c in aplicadas if c["de"] == nombre and c["a"]}
            destino = next(iter(destinos)) if len(destinos) == 1 else None
            if destino and not self.productos.obtener_producto_por_nombre(destino, usuario_id):
                producto.nombre = destino
                self.productos.actualizar_producto(producto)
                afectados.append(producto.id)
                cambios.append({"producto": nombre, "a": destino, "accion": "renombrado"})
            elif self.productos.eliminar_inventado_por_foto(producto.id, historial_id, usuario_id):
                inventario.pop(producto.id, None)
                cambios.append({"producto": nombre, "a": destino, "accion": "eliminado"})
            else:
                cambios.append({"producto": nombre, "a": destino, "accion": "conservado"})

        for nombre, vistos in despues.items():
            producto, creado = self._obtener_o_crear_producto(nombre, usuario_id)
            inv = inventario.get(producto.id)
            if creado or inv is None:
                cantidad = self._inicializar_en_lote(producto, vistos, lote_id, usuario_id, historial_id)
                cambios.append({"producto": nombre, "a": None, "accion": "nuevo", "cantidad": cantidad})
                continue
            if not (es_de_foto(producto) and se_cuenta_por_unidad(producto)) or inv.cantidad_actual == vistos:
                continue
            anterior = inv.cantidad_actual
            inv.cantidad_actual = float(vistos)
            self.stock.actualizar_inventario_actual(inv)
            self.stock.marcar_conteo_de_foto(producto.id, lote_id)
            afectados.append(producto.id)
            self._registrar_movimiento(
                producto.id, lote_id, usuario_id,
                tipo="ENTRADA" if vistos > anterior else "SALIDA",
                motivo="AJUSTE_MANUAL",
                cantidad=abs(vistos - anterior),
                detalles={
                    "origen": "correccion_ia",
                    "historial_deteccion_id": historial_id,
                    "stock_anterior": anterior,
                    "stock_nuevo": float(vistos),
                },
            )
            cambios.append({"producto": nombre, "a": None, "accion": "ajustado", "antes": anterior, "despues": float(vistos)})

        if afectados:
            self.movimientos.marcar_corregidos_por_historial(historial_id, afectados)
        return cambios

    @staticmethod
    def _contar_por_producto(detecciones: list) -> Dict[str, int]:
        conteo: Dict[str, int] = {}
        for det in detecciones:
            nombre = det.get("objeto_espanol") or det["objeto"]
            conteo[nombre] = conteo.get(nombre, 0) + 1
        return conteo

    def _obtener_o_crear_producto(self, nombre: str, usuario_id: str) -> Tuple[Producto, bool]:
        """
        Busca el producto en el catálogo del usuario; si no existe, lo crea para él.
        Devuelve (producto, creado). Uno creado aquí queda con la unidad "por confirmar":
        la base lo reconoce por DESCRIPCION_CREADO_POR_FOTO.
        """
        producto = self.productos.obtener_producto_por_nombre(nombre, usuario_id)
        if producto:
            return producto, False
        logger.info(f"Producto nuevo detectado por IA, creando en BD: {nombre}")
        return self.productos.guardar_producto(Producto(
            id=None,
            usuario_id=usuario_id,
            nombre=nombre,
            categoria="Agrícola / Cosecha",
            unidad_medida="unidad",
            descripcion=DESCRIPCION_CREADO_POR_FOTO,
        )), True

    def _inicializar_en_lote(
        self, producto: Producto, vistos: int, lote_id: int, usuario_id: str, historial_id: Optional[int],
    ) -> float:
        """
        Primera vez que el producto aparece en este lote: lo agrega con lo que se vio si se cuenta
        por unidad, o en 0 si se mide por peso (la foto no sabe cuánto pesa). Queda como
        "conteo de la foto" hasta que el campesino ponga la cantidad real.
        """
        cantidad = float(vistos) if se_cuenta_por_unidad(producto) else 0.0
        self.stock.guardar_inventario_actual(InventarioActual(
            id=None,
            producto_id=producto.id,
            lote_id=lote_id,
            cantidad_actual=cantidad,
            umbral_minimo=UMBRAL_MINIMO_INICIAL,
        ))
        self.stock.marcar_conteo_de_foto(producto.id, lote_id)
        if cantidad > 0:
            self._registrar_movimiento(
                producto.id, lote_id, usuario_id,
                tipo="ENTRADA",
                motivo="AJUSTE_INVENTARIO",
                cantidad=cantidad,
                detalles={
                    "origen": "conteo_inicial_foto",
                    "historial_deteccion_id": historial_id,
                    "stock_anterior": 0.0,
                    "stock_nuevo": cantidad,
                },
            )
        return cantidad

    def _sincronizar_detectados(
        self, conteo: Dict[str, int], anterior: Dict[int, InventarioActual],
        lote_id: int, usuario_id: str, historial_id: Optional[int],
    ) -> Tuple[Set[int], List[dict]]:
        """
        La foto descubre productos; no mueve cantidades registradas.
        - Producto nuevo, o que aparece por primera vez en este lote: se agrega con lo que se vio
          (ver _inicializar_en_lote).
        - Producto que ya está registrado en el lote: su cantidad no cambia. Si se cuenta por unidad
          y la foto vio otra cantidad, se informa: solo el campesino sabe si vendió, se dañó o quedó
          fuera de la foto, y lo registra en Movimientos.
        Devuelve los ids procesados y qué pasó con cada uno.
        """
        procesados: Set[int] = set()
        resumen: List[dict] = []

        for nombre, vistos in conteo.items():
            producto, creado = self._obtener_o_crear_producto(nombre, usuario_id)
            procesados.add(producto.id)
            inventario = anterior.get(producto.id)
            fila = {
                "producto_id": producto.id,
                "nombre": nombre,
                "vistos": vistos,
                "unidad": producto.unidad_medida,
                "se_cuenta_por_unidad": se_cuenta_por_unidad(producto),
            }
            if creado or inventario is None:
                cantidad = self._inicializar_en_lote(producto, vistos, lote_id, usuario_id, historial_id)
                resumen.append({**fila, "estado": "nuevo" if creado else "agregado", "cantidad_registrada": cantidad})
            else:
                resumen.append({**fila, "estado": "visto", "cantidad_registrada": inventario.cantidad_actual})
        return procesados, resumen

    def _no_vistos(
        self, anterior: Dict[int, InventarioActual], procesados: Set[int], usuario_id: str,
    ) -> List[dict]:
        """
        Lo que tienes registrado en el lote y no salió en la foto. Su cantidad NO cambia:
        que algo no salga en la foto no quiere decir que se vendió o se acabó.
        """
        resultado = []
        for producto_id, inventario in anterior.items():
            if producto_id in procesados or inventario.cantidad_actual <= 0:
                continue
            producto = self.productos.obtener_producto_por_id(producto_id, usuario_id)
            if producto:
                resultado.append({
                    "producto_id": producto_id,
                    "nombre": producto.nombre,
                    "cantidad_registrada": inventario.cantidad_actual,
                    "unidad": producto.unidad_medida,
                })
        return sorted(resultado, key=lambda r: r["nombre"])

    def _registrar_movimiento(
        self, producto_id: int, lote_id: int, usuario_id: str,
        tipo: str, motivo: str, cantidad: float, detalles: dict,
    ) -> None:
        logger.info(f"Registrando movimiento [{tipo}] para producto ID {producto_id}: delta {cantidad}")
        self.movimientos.registrar_movimiento(MovimientoInventario(
            id=None,
            producto_id=producto_id,
            lote_id=lote_id,
            usuario_id=usuario_id,
            tipo_movimiento=tipo,
            motivo_movimiento=motivo,
            cantidad=cantidad,
            detalles=detalles,
        ))

    def _registrar_consumo(
        self, proveedor: str, nombre_modelo: str, lote_id: int,
        filename: str, total_objetos: int, duracion: float, usuario_id: Optional[str] = None,
    ) -> None:
        if not self.consumo:
            return
        try:
            registrar_consumo_vision(
                self.consumo, self.modelo, proveedor, nombre_modelo,
                lote_id, filename, total_objetos, duracion, usuario_id,
            )
        except Exception as error:
            logger.warning(f"⚠️ No se pudo registrar el consumo de IA: {error}")
