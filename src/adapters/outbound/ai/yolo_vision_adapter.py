import os
import threading
import time
from typing import Optional

import torch
from PIL import Image, ImageOps
from sqlalchemy import text
from ultralytics import YOLO

from src.core.logger import logger
from src.adapters.outbound.ai.vision_errors import ErrorModeloVision
from src.adapters.outbound.ai.vision_vocabulario import (
    CLASES_COCO_ALIMENTOS,
    DISTRACTORES_YOLO_WORLD,
    VOCABULARIO_YOLO_WORLD,
    normalizar_nombre_producto,
)

def _env_float(nombre: str, defecto: float) -> float:
    try:
        return float(os.getenv(nombre, defecto))
    except ValueError:
        return defecto

def _env_bool(nombre: str, defecto: bool) -> bool:
    valor = os.getenv(nombre)
    return defecto if valor is None else valor.strip().lower() in ("1", "true", "si", "sí", "yes")

class YoloVisionAdapter:
    provider = "ultralytics"
    _modelos: dict[str, YOLO] = {}
    _clases_actuales: dict[str, tuple] = {}
    _lock = threading.Lock()

    def __init__(self, model_path: Optional[str] = None, db_engine=None, usuario_id: Optional[str] = None):
        self.db_engine = db_engine
        self.usuario_id = usuario_id
        self.model_path = model_path or os.getenv("YOLO_MODEL_PATH", "yolov8s-worldv2.pt")
        self.model_name = os.path.basename(self.model_path)
        self.es_world = "world" in self.model_name.lower()
        self.confianza_minima = _env_float("YOLO_CONFIANZA", 0.35)
        self.iou = _env_float("YOLO_IOU", 0.5)
        self.imgsz = int(_env_float("YOLO_IMGSZ", 1024))
        self.agrupar = _env_bool("YOLO_AGRUPAR", True)
        self.margen_grupo = _env_float("YOLO_MARGEN_GRUPO", 0.3)
        self.area_minima = _env_float("YOLO_AREA_MINIMA", 0.0005)
        self.device = os.getenv("YOLO_DEVICE") or self._detectar_dispositivo()
        self.ids_productos_detectables: Optional[set[int]] = None
        self.vocabulario = self._construir_vocabulario()
        self.model = self._cargar_modelo()
        self._reiniciar_consumo()

    def detectar_objetos(self, image_path: str) -> list:
        """
        Devuelve [{"objeto": str, "confianza": 0-1, "caja": {x1, y1, x2, y2}}]
        con nombres en español y cajas en píxeles de la imagen original.
        """
        self._reiniciar_consumo()
        imagen = self._abrir_imagen(image_path)

        try:
            inicio = time.perf_counter()
            with YoloVisionAdapter._lock:
                self._aplicar_clases()
                resultados = self.model.predict(
                    source=imagen,
                    conf=self.confianza_minima,
                    iou=self.iou,
                    imgsz=self.imgsz,
                    device=self.device,
                    agnostic_nms=True,
                    verbose=False,
                )
            self.last_duracion_modelo = round(time.perf_counter() - inicio, 2)
        except Exception as error:
            logger.error(f"❌ [YOLO] Error en la inferencia: {error}")
            raise ErrorModeloVision(f"El modelo YOLO no pudo analizar la imagen: {error}") from error

        detecciones = self._convertir_resultados(resultados, imagen.width * imagen.height)
        crudas = len(detecciones)
        if self.agrupar:
            detecciones = self._agrupar_cajas(detecciones)
            detecciones = self._quitar_contenidas(detecciones)

        resumen = {}
        for d in detecciones:
            resumen[d["objeto"]] = resumen.get(d["objeto"], 0) + 1
        logger.info(
            f"✅ [YOLO] {self.model_name}: {crudas} cajas → {len(detecciones)} grupos "
            f"{resumen} en {self.last_duracion_modelo}s ({self.device})"
        )
        return detecciones

    def _construir_vocabulario(self) -> dict:
        """
        Clase del modelo (inglés) → nombre del producto (español).

        Con base de datos: solo los productos del catálogo que tienen traducción.
        Sin base de datos o con el catálogo vacío: todo el vocabulario disponible.
        """
        disponible = VOCABULARIO_YOLO_WORLD if self.es_world else CLASES_COCO_ALIMENTOS
        excluidos = {
            normalizar_nombre_producto(p)
            for p in os.getenv("YOLO_EXCLUIR", "").split(",") if p.strip()
        }
        disponible = {
            ingles: espanol for ingles, espanol in disponible.items()
            if normalizar_nombre_producto(espanol) not in excluidos
        }

        catalogo = self._leer_catalogo()
        if catalogo is None:
            return disponible

        ids_por_nombre: dict[str, set[int]] = {}
        for producto_id, nombre in catalogo:
            ids_por_nombre.setdefault(normalizar_nombre_producto(nombre), set()).add(producto_id)

        vocabulario = {
            ingles: espanol for ingles, espanol in disponible.items()
            if normalizar_nombre_producto(espanol) in ids_por_nombre
        }
        nombres_buscados = {normalizar_nombre_producto(v) for v in vocabulario.values()}
        self.ids_productos_detectables = {
            pid for nombre in nombres_buscados for pid in ids_por_nombre[nombre]
        }

        sin_traduccion = sorted(set(ids_por_nombre) - nombres_buscados - excluidos)
        if sin_traduccion:
            logger.info(
                f"[YOLO] Productos del catálogo que YOLO no busca (sin traducción en "
                f"VOCABULARIO_YOLO_WORLD): {sin_traduccion}. Su stock no se modificará."
            )

        if not vocabulario:
            logger.info("[YOLO] Ningún producto del catálogo tiene traducción; se usa el vocabulario completo.")
            return disponible
        return vocabulario

    def _leer_catalogo(self) -> Optional[list[tuple[int, str]]]:
        """Lee (id, nombre) del catálogo del usuario. None si no hay conexión."""
        if self.db_engine is None:
            return None
        sql = "SELECT id, nombre FROM inventario.productos WHERE nombre IS NOT NULL"
        params = {}
        if self.usuario_id:
            sql += " AND usuario_id = :usuario_id"
            params["usuario_id"] = self.usuario_id
        try:
            with self.db_engine.connect() as conexion:
                filas = conexion.execute(text(sql), params).fetchall()
            return [(int(fila[0]), str(fila[1])) for fila in filas]
        except Exception as error:
            logger.warning(f"⚠️ [YOLO] No se pudo leer el catálogo de productos: {error}")
            return None

    def _clases_modelo(self) -> tuple:
        if not self.es_world:
            return ()
        return tuple(self.vocabulario.keys()) + tuple(DISTRACTORES_YOLO_WORLD)

    def _cargar_modelo(self) -> YOLO:
        if self.model_path in YoloVisionAdapter._modelos:
            return YoloVisionAdapter._modelos[self.model_path]

        logger.info(f"📦 [YOLO] Cargando modelo {self.model_path}...")
        try:
            modelo = self._cargar_pesos(self.model_path)
        except Exception as error:
            logger.error(f"❌ [YOLO] No se pudo cargar {self.model_path}: {error}")
            raise ErrorModeloVision(
                f"No se pudo cargar el modelo YOLO '{self.model_name}'. "
                "Revisa que ultralytics esté actualizado y que el archivo del modelo sea válido."
            ) from error

        YoloVisionAdapter._modelos[self.model_path] = modelo
        return modelo

    def _aplicar_clases(self) -> None:
        """Configura YOLO-World con los productos actuales, solo si cambiaron."""
        if not self.es_world:
            return
        clases = self._clases_modelo()
        if YoloVisionAdapter._clases_actuales.get(self.model_path) == clases:
            return
        logger.info(f"[YOLO] Buscando {len(self.vocabulario)} productos: {sorted(set(self.vocabulario.values()))}")
        self.model.set_classes(list(clases))
        YoloVisionAdapter._clases_actuales[self.model_path] = clases

    @staticmethod
    def _cargar_pesos(ruta: str) -> YOLO:
        """
        Las versiones recientes de PyTorch cargan con weights_only=True por defecto,
        lo que rompe algunos pesos de Ultralytics. Se desactiva SOLO durante la carga.
        ⚠️ Usa únicamente archivos .pt de fuentes confiables.
        """
        original = torch.load

        def torch_load_compatible(*args, **kwargs):
            kwargs["weights_only"] = False
            return original(*args, **kwargs)

        torch.load = torch_load_compatible
        try:
            return YOLO(ruta)
        finally:
            torch.load = original

    @staticmethod
    def _detectar_dispositivo() -> str:
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
        return "cpu"

    @staticmethod
    def _abrir_imagen(image_path: str) -> Image.Image:
        """Abre la foto en su orientación real (EXIF), igual que el adaptador de Gemini."""
        try:
            with Image.open(image_path) as original:
                return ImageOps.exif_transpose(original).convert("RGB")
        except Exception as error:
            raise ErrorModeloVision(f"No se pudo abrir la imagen: {error}") from error

    def _convertir_resultados(self, resultados, area_imagen: int) -> list:
        detecciones = []
        descartadas: dict[str, int] = {}

        for resultado in resultados:
            nombres = resultado.names
            for caja, confianza, clase_id in zip(
                resultado.boxes.xyxy.tolist(),
                resultado.boxes.conf.tolist(),
                resultado.boxes.cls.tolist(),
            ):
                clase = nombres[int(clase_id)]
                nombre = self.vocabulario.get(clase.lower())
                x1, y1, x2, y2 = caja

                if not nombre:
                    descartadas[clase] = descartadas.get(clase, 0) + 1
                    continue
                if (x2 - x1) * (y2 - y1) < self.area_minima * area_imagen:
                    continue

                detecciones.append({
                    "objeto": normalizar_nombre_producto(nombre),
                    "confianza": round(float(confianza), 4),
                    "caja": {"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2)},
                })

        if descartadas:
            logger.info(f"[YOLO] Descartadas (no son productos): {descartadas}")
        return detecciones

    @staticmethod
    def _expandir(caja: dict, margen: float) -> dict:
        dx = (caja["x2"] - caja["x1"]) * margen
        dy = (caja["y2"] - caja["y1"]) * margen
        return {"x1": caja["x1"] - dx, "y1": caja["y1"] - dy,
                "x2": caja["x2"] + dx, "y2": caja["y2"] + dy}

    @staticmethod
    def _se_tocan(a: dict, b: dict) -> bool:
        return a["x1"] < b["x2"] and b["x1"] < a["x2"] and a["y1"] < b["y2"] and b["y1"] < a["y2"]

    def _agrupar_cajas(self, detecciones: list) -> list:
        """
        Une en un solo grupo las cajas del mismo producto que se solapan o están
        cerca (ej. cada fresa de la canasta → un grupo "fresa"), igual que Gemini.
        Así el conteo no cambia según el modelo usado.
        """
        grupos = [dict(d, caja=dict(d["caja"])) for d in detecciones]

        hubo_cambios = True
        while hubo_cambios:
            hubo_cambios = False
            for i in range(len(grupos)):
                for j in range(i + 1, len(grupos)):
                    a, b = grupos[i], grupos[j]
                    if a["objeto"] != b["objeto"]:
                        continue
                    if self._se_tocan(
                        self._expandir(a["caja"], self.margen_grupo),
                        self._expandir(b["caja"], self.margen_grupo),
                    ):
                        a["caja"] = {
                            "x1": min(a["caja"]["x1"], b["caja"]["x1"]),
                            "y1": min(a["caja"]["y1"], b["caja"]["y1"]),
                            "x2": max(a["caja"]["x2"], b["caja"]["x2"]),
                            "y2": max(a["caja"]["y2"], b["caja"]["y2"]),
                        }
                        a["confianza"] = max(a["confianza"], b["confianza"])
                        grupos.pop(j)
                        hubo_cambios = True
                        break
                if hubo_cambios:
                    break

        return sorted(grupos, key=lambda d: d["confianza"], reverse=True)

    @staticmethod
    def _area(caja: dict) -> float:
        return max(0, caja["x2"] - caja["x1"]) * max(0, caja["y2"] - caja["y1"])

    def _quitar_contenidas(self, detecciones: list, umbral: float = 0.6) -> list:
        """
        Elimina detecciones pequeñas que quedan casi dentro de un grupo más grande
        de OTRO producto. Ej.: la corona verde del racimo detectada como
        "calabacín" dentro del grupo "banano", o una fresa con hojas detectada
        como "brócoli" dentro del grupo "fresa".
        """
        conservadas = []
        for d in detecciones:
            area_d = self._area(d["caja"])
            contenida = any(
                otra is not d
                and otra["objeto"] != d["objeto"]
                and self._area(otra["caja"]) > area_d * 1.5
                and self._solapamiento_en(d["caja"], otra["caja"]) >= umbral
                for otra in detecciones
            )
            if contenida:
                logger.info(f"[YOLO] Descartada '{d['objeto']}': está dentro de otro grupo")
            else:
                conservadas.append(d)
        return conservadas

    def _solapamiento_en(self, pequena: dict, grande: dict) -> float:
        """Qué fracción de la caja pequeña queda dentro de la grande (0 a 1)."""
        ancho = max(0, min(pequena["x2"], grande["x2"]) - max(pequena["x1"], grande["x1"]))
        alto = max(0, min(pequena["y2"], grande["y2"]) - max(pequena["y1"], grande["y1"]))
        area = self._area(pequena)
        return (ancho * alto) / area if area else 0.0

    def _reiniciar_consumo(self) -> None:
        self.last_prompt_tokens = None
        self.last_output_tokens = None
        self.last_total_tokens = None
        self.last_costo_estimado = 0.0
        self.last_duracion_modelo = None
