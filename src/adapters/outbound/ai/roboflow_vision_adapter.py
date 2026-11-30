import os
import time
import unicodedata
from typing import Any, Optional

from inference_sdk import InferenceHTTPClient
from PIL import Image, ImageOps
from sqlalchemy import text

from src.core.logger import logger
from src.adapters.outbound.ai.roboflow_clases import CLASES_ROBOFLOW, ESTADOS_CONOCIDOS
from src.adapters.outbound.ai.vision_errors import ErrorModeloVision
from src.adapters.outbound.ai.vision_postproceso import agrupar_cajas, quitar_contenidas
from src.adapters.outbound.ai.vision_vocabulario import normalizar_nombre_producto

def _env_float(nombre: str, defecto: float) -> float:
    try:
        return float(os.getenv(nombre, defecto))
    except ValueError:
        return defecto

def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")

class RoboflowVisionAdapter:
    provider = "roboflow"

    def __init__(self, db_engine=None, usuario_id: Optional[str] = None):
        self.usuario_id = usuario_id
        api_key = os.getenv("ROBOFLOW_API_KEY")
        self.workspace_name = os.getenv("ROBOFLOW_WORKSPACE")
        self.workflow_id = os.getenv("ROBOFLOW_WORKFLOW_ID")

        faltantes = [n for n, v in (
            ("ROBOFLOW_API_KEY", api_key),
            ("ROBOFLOW_WORKSPACE", self.workspace_name),
            ("ROBOFLOW_WORKFLOW_ID", self.workflow_id),
        ) if not v]
        if faltantes:
            raise ErrorModeloVision(f"Roboflow no está configurado. Faltan: {', '.join(faltantes)}.")

        self.model_name = self.workflow_id
        self.db_engine = db_engine
        self.confianza_minima = _env_float("ROBOFLOW_CONFIANZA", 0.4)
        self.max_lado = int(_env_float("ROBOFLOW_MAX_LADO", 1280))
        self.agrupar = os.getenv("ROBOFLOW_AGRUPAR", "true").strip().lower() in ("1", "true", "si", "sí")
        costo = os.getenv("ROBOFLOW_COSTO_POR_IMAGEN")
        self.costo_por_imagen = float(costo) if costo else None
        self.client = InferenceHTTPClient(api_url="https://serverless.roboflow.com", api_key=api_key)
        self.ids_productos_detectables = self._calcular_ids_detectables()
        self._reiniciar_consumo()

    def detectar_objetos(self, image_path: str) -> list:
        self._reiniciar_consumo()
        ruta_envio, escala_x, escala_y, ancho, alto = self._preparar_imagen(image_path)

        try:
            inicio = time.perf_counter()
            resultado = self.client.run_workflow(
                workspace_name=self.workspace_name,
                workflow_id=self.workflow_id,
                images={"image": ruta_envio},
                use_cache=False,
            )
            self.last_duracion_modelo = round(time.perf_counter() - inicio, 2)
        except Exception as error:
            logger.error(f"❌ [Roboflow] Error ejecutando el workflow: {error}")
            raise ErrorModeloVision(f"No se pudo analizar la imagen con Roboflow: {error}") from error
        finally:
            if ruta_envio != image_path and os.path.exists(ruta_envio):
                os.remove(ruta_envio)

        self.last_costo_estimado = self.costo_por_imagen

        predicciones = []
        self._buscar_predicciones(resultado, predicciones, vistos=set())

        detecciones = []
        for pred in predicciones:
            det = self._formatear(pred, escala_x, escala_y, ancho, alto)
            if det:
                detecciones.append(det)

        crudas = len(detecciones)
        if self.agrupar:
            detecciones = quitar_contenidas(agrupar_cajas(detecciones))

        logger.info(
            f"✅ [Roboflow] {self.workflow_id}: {len(predicciones)} predicciones → "
            f"{crudas} válidas → {len(detecciones)} grupos en {self.last_duracion_modelo}s"
        )
        return detecciones

    @staticmethod
    def producto_desde_clase(clase: str) -> tuple[str, Optional[str]]:
        """'banano_maduro' → ('banano', 'maduro'); 'Ajo' → ('ajo', None)."""
        clave = str(clase).strip().lower()
        if clave in CLASES_ROBOFLOW:
            producto, estado = CLASES_ROBOFLOW[clave]
            return normalizar_nombre_producto(producto), estado

        partes = clave.replace("-", " ").replace("_", " ").split()
        estados = {_sin_tildes(e) for e in ESTADOS_CONOCIDOS}
        estado = None
        if len(partes) > 1 and _sin_tildes(partes[-1]) in estados:
            estado = partes.pop()
        return normalizar_nombre_producto(" ".join(partes)), estado

    def _calcular_ids_detectables(self) -> Optional[set[int]]:
        if self.db_engine is None or not CLASES_ROBOFLOW:
            logger.warning(
                "⚠️ [Roboflow] Sin catálogo o sin CLASES_ROBOFLOW: la reconciliación "
                "podría poner en 0 productos que el modelo no conoce."
            )
            return None

        conocidos = {normalizar_nombre_producto(p) for p, _ in CLASES_ROBOFLOW.values()}
        sql = "SELECT id, nombre FROM inventario.productos WHERE nombre IS NOT NULL"
        params = {}
        if self.usuario_id:
            sql += " AND usuario_id = :usuario_id"
            params["usuario_id"] = self.usuario_id
        try:
            with self.db_engine.connect() as conexion:
                filas = conexion.execute(text(sql), params).fetchall()
        except Exception as error:
            logger.warning(f"⚠️ [Roboflow] No se pudo leer el catálogo: {error}")
            return None

        return {int(f[0]) for f in filas if normalizar_nombre_producto(f[1]) in conocidos}

    def _preparar_imagen(self, image_path: str):
        """
        Aplica la rotación EXIF y reduce la imagen para enviarla más rápido.
        Devuelve la ruta a enviar y la escala para volver al tamaño original.
        """
        try:
            with Image.open(image_path) as original:
                img = ImageOps.exif_transpose(original).convert("RGB")
        except Exception as error:
            raise ErrorModeloVision(f"No se pudo abrir la imagen: {error}") from error

        ancho, alto = img.size
        img.thumbnail((self.max_lado, self.max_lado), Image.Resampling.LANCZOS)
        ruta_envio = f"{image_path}.roboflow.jpg"
        img.save(ruta_envio, format="JPEG", quality=90)
        return ruta_envio, ancho / img.width, alto / img.height, ancho, alto

    @staticmethod
    def _es_prediccion(valor: dict) -> bool:
        """Una detección real tiene clase y caja (x, y, width, height)."""
        if "class" not in valor:
            return False
        return all(isinstance(valor.get(k), (int, float)) for k in ("x", "y", "width", "height"))

    def _buscar_predicciones(self, valor: Any, salida: list, vistos: set) -> None:
        """Recorre la respuesta del workflow y junta las predicciones (sin repetir)."""
        if isinstance(valor, dict):
            if self._es_prediccion(valor):
                clave = valor.get("detection_id") or (
                    valor["class"], valor["x"], valor["y"], valor["width"], valor["height"]
                )
                if clave not in vistos:
                    vistos.add(clave)
                    salida.append(valor)
                return
            for elemento in valor.values():
                self._buscar_predicciones(elemento, salida, vistos)
        elif isinstance(valor, list):
            for elemento in valor:
                self._buscar_predicciones(elemento, salida, vistos)

    def _formatear(self, pred: dict, escala_x: float, escala_y: float, ancho: int, alto: int) -> Optional[dict]:
        confianza = float(pred.get("confidence", 0.0))
        if confianza > 1:
            confianza /= 100
        if confianza < self.confianza_minima:
            return None

        producto, estado = self.producto_desde_clase(pred["class"])
        if not producto:
            return None

        x, y = float(pred["x"]), float(pred["y"])
        w, h = float(pred["width"]), float(pred["height"])

        def limitar(valor: float, maximo: int) -> int:
            return max(0, min(int(valor), maximo))

        deteccion = {
            "objeto": producto,
            "confianza": round(confianza, 4),
            "caja": {
                "x1": limitar((x - w / 2) * escala_x, ancho),
                "y1": limitar((y - h / 2) * escala_y, alto),
                "x2": limitar((x + w / 2) * escala_x, ancho),
                "y2": limitar((y + h / 2) * escala_y, alto),
            },
        }
        if estado:
            deteccion["estado"] = estado
        return deteccion

    def _reiniciar_consumo(self) -> None:
        self.last_prompt_tokens = None
        self.last_output_tokens = None
        self.last_total_tokens = None
        self.last_costo_estimado = None
        self.last_duracion_modelo = None