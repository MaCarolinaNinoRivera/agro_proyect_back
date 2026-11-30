import io
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Optional

from google import genai
from google.genai import types
from PIL import Image, ImageOps
from sqlalchemy import text

from src.core.logger import logger
from src.core.settings import get_config
from src.core.secretos import obtener_secreto

from src.adapters.outbound.ai.vision_errors import ErrorModeloVision
from src.adapters.outbound.ai.vision_fichas import candidatos
from src.adapters.outbound.ai.vision_prompts import PROMPT_DETECCION_PRODUCTOS, prompt_verificacion
from src.adapters.outbound.ai.vision_vocabulario import normalizar_nombre_producto

_config = get_config()

TAMANO_MAXIMO_IMAGEN = int(getattr(_config, "TAMANO_MAXIMO_IMAGEN", 1024))
CALIDAD_JPEG = int(getattr(_config, "CALIDAD_JPEG", 85))
RESOLUCION_RECOMENDADA = int(getattr(_config, "RESOLUCION_RECOMENDADA", 800))
VISION_MAX_RECORTES = int(getattr(_config, "VISION_MAX_RECORTES", 12))
VISION_UMBRAL_CONFIANZA = float(getattr(_config, "VISION_UMBRAL_CONFIANZA", 0.85))
CONFIANZA_PARA_CAMBIAR = float(getattr(_config, "CONFIANZA_PARA_CAMBIAR", 0.6))
LADO_RECORTE = int(getattr(_config, "LADO_RECORTE", 768))
LADO_RECORTE_MINIMO = int(getattr(_config, "LADO_RECORTE_MINIMO", 250))
MARGEN_RECORTE = float(getattr(_config, "MARGEN_RECORTE", 0.08))
VISION_VERIFICAR = getattr(_config, "VISION_VERIFICAR", True)
VISION_DEBUG_DIR = getattr(_config, "VISION_DEBUG_DIR", None)
VISION_MODEL_CODE = getattr(_config, "VISION_MODEL_CODE", "vision_v1")

def _verificacion_activa() -> tuple:
    """
    Encendida por defecto: solo se apaga si VISION_VERIFICAR dice explícitamente false/0/no/off.
    Se lee en cada análisis (no al importar) y tolera comillas y espacios ("true", 'True ').
    Devuelve (activa, valor_crudo) para poder mostrar en el registro qué se encontró.
    """
    if VISION_VERIFICAR is None:
        return True, None
    crudo = str(VISION_VERIFICAR)
    valor = crudo.strip().strip("\"'").strip().lower()
    return valor not in ("0", "false", "no", "off", "n", "falso"), crudo

def _carpeta_depuracion() -> Optional[str]:
    """Si VISION_DEBUG_DIR está definida, ahí se guardan los recortes y la respuesta de la verificación."""
    carpeta = str(VISION_DEBUG_DIR).strip().strip("\"'") if VISION_DEBUG_DIR else ""
    if not carpeta:
        return None
    try:
        os.makedirs(carpeta, exist_ok=True)
        return carpeta
    except OSError as error:
        logger.warning(f"⚠️ [Vision AI] No se pudo crear VISION_DEBUG_DIR={carpeta}: {error}")
        return None

@dataclass
class ConfigModelo:
    nombre_modelo: str
    temperature: float
    max_output_tokens: int
    precio_entrada_millon: Optional[float] = None
    precio_salida_millon: Optional[float] = None

@dataclass
class ImagenPreparada:
    contenido: bytes
    ancho_original: int
    alto_original: int
    ancho_procesado: int
    alto_procesado: int

class GeminiVisionAdapter:
    provider = "gemini"

    def __init__(self, db_engine):
        self.db_engine = db_engine
        self.model_name: Optional[str] = None

        api_key = obtener_secreto("GEMINI_API_KEY", obligatorio=False) or os.getenv("GOOGLE_API_KEY")
        self.client = genai.Client(api_key=api_key) if api_key else genai.Client()

        self._reiniciar_consumo()

    def detectar_objetos(self, image_path: str) -> list:
        """
        Analiza la imagen y devuelve:
            [{"objeto": str, "confianza": float, "caja": {x1, y1, x2, y2}}]

        Lanza ErrorModeloVision si el análisis falla, para que el caso de uso
        no confunda un error con "no hay productos" y no borre el stock.
        """
        self._reiniciar_consumo()

        config = self._obtener_configuracion_modelo(VISION_MODEL_CODE)
        self.model_name = config.nombre_modelo
        logger.info(
            f"🤖 [Vision AI] Modelo: {config.nombre_modelo} "
            f"(temperatura {config.temperature}, máx. {config.max_output_tokens} tokens)"
        )

        imagen = self._preparar_imagen(image_path)
        if max(imagen.ancho_original, imagen.alto_original) < RESOLUCION_RECOMENDADA:
            logger.warning(
                f"⚠️ [Vision AI] Imagen pequeña ({imagen.ancho_original}x{imagen.alto_original} px): "
                f"la detección es más precisa con fotos de al menos {RESOLUCION_RECOMENDADA} px."
            )

        try:
            inicio = time.perf_counter()
            respuesta = self._llamar_modelo(config, imagen)
            duracion = time.perf_counter() - inicio
        except Exception as error:
            logger.error(f"❌ [Vision AI] Error llamando a Gemini: {error}")
            raise ErrorModeloVision(f"No se pudo consultar el modelo de visión: {error}") from error

        self._leer_consumo(respuesta, config, duracion)

        texto = self._extraer_texto(respuesta)
        items = self._extraer_json_seguro(texto)
        if items is None:
            logger.error(f"❌ [Vision AI] Respuesta no válida: {texto[:500]}")
            raise ErrorModeloVision(
                "El modelo devolvió una respuesta que no se pudo interpretar. "
                "El inventario no se modificó."
            )

        detecciones = self._formatear_detecciones(items, imagen)
        self._registrar_detecciones("Primera pasada (foto completa)", detecciones)

        activa, crudo = _verificacion_activa()
        if not activa:
            logger.info(f"🔎 [Vision AI] Verificación de recortes desactivada (VISION_VERIFICAR={crudo!r})")
        elif detecciones:
            detecciones = self._verificar_recortes(config, image_path, detecciones)
            self._registrar_detecciones("Resultado final (después de verificar)", detecciones)
        logger.info(
            f"✅ [Vision AI] {len(detecciones)} detecciones, "
            f"{self.last_total_tokens} tokens, {self.last_duracion_modelo or duracion:.2f}s"
            + (" (detección + verificación)" if (self.last_verificacion or {}).get("recortes") else "")
        )
        return detecciones

    def _obtener_configuracion_modelo(self, codigo_modelo: str) -> ConfigModelo:
        query = text("""
            SELECT nombre_modelo, parametros_extra
            FROM auditores.configuracion_modelo
            WHERE codigo = :codigo AND esta_activo = true
        """)
        with self.db_engine.connect() as connection:
            fila = connection.execute(query, {"codigo": codigo_modelo}).fetchone()

        if not fila:
            raise ErrorModeloVision(
                f"No hay un modelo activo con código '{codigo_modelo}' "
                "en auditores.configuracion_modelo."
            )

        nombre_modelo, params = fila[0], (fila[1] or {})
        return ConfigModelo(
            nombre_modelo=nombre_modelo,
            temperature=params.get("temperature", 0.0),
            max_output_tokens=params.get("max_output_tokens", 4096),
            precio_entrada_millon=params.get("precio_entrada_millon"),
            precio_salida_millon=params.get("precio_salida_millon"),
        )

    @staticmethod
    def _preparar_imagen(image_path: str) -> ImagenPreparada:
        with Image.open(image_path) as original:
            img = ImageOps.exif_transpose(original)
            ancho_original, alto_original = img.size

            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((TAMANO_MAXIMO_IMAGEN, TAMANO_MAXIMO_IMAGEN), Image.Resampling.LANCZOS)

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=CALIDAD_JPEG)

            return ImagenPreparada(
                contenido=buffer.getvalue(),
                ancho_original=ancho_original,
                alto_original=alto_original,
                ancho_procesado=img.width,
                alto_procesado=img.height,
            )

    def _llamar_modelo(self, config: ConfigModelo, imagen: ImagenPreparada):
        return self.client.models.generate_content(
            model=config.nombre_modelo,
            contents=[
                {"mime_type": "image/jpeg", "data": imagen.contenido},
                PROMPT_DETECCION_PRODUCTOS,
            ],
            config=types.GenerateContentConfig(
                temperature=config.temperature,
                max_output_tokens=config.max_output_tokens,
            ),
        )

    def _reiniciar_consumo(self) -> None:
        """Evita que una llamada reporte los tokens de la anterior."""
        self.last_prompt_tokens: Optional[int] = None
        self.last_output_tokens: Optional[int] = None
        self.last_total_tokens: Optional[int] = None
        self.last_costo_estimado: Optional[float] = None
        self.last_duracion_modelo: Optional[float] = None
        self.last_verificacion: Optional[dict] = None

    def _leer_consumo(self, respuesta, config: ConfigModelo, duracion: float) -> None:
        """Suma el consumo de cada llamada (detección + verificación) al del análisis actual."""
        self.last_duracion_modelo = round((self.last_duracion_modelo or 0) + duracion, 2)

        uso = getattr(respuesta, "usage_metadata", None)
        if not uso:
            logger.warning("⚠️ [Vision AI] Gemini no devolvió usage_metadata; tokens desconocidos.")
            return

        entrada = getattr(uso, "prompt_token_count", 0) or 0
        salida = getattr(uso, "candidates_token_count", 0) or 0
        total = getattr(uso, "total_token_count", 0) or (entrada + salida)

        self.last_prompt_tokens = (self.last_prompt_tokens or 0) + entrada
        self.last_output_tokens = (self.last_output_tokens or 0) + salida
        self.last_total_tokens = (self.last_total_tokens or 0) + total

        if config.precio_entrada_millon is not None and config.precio_salida_millon is not None:
            salida_cobrada = total - entrada
            costo = (
                entrada / 1_000_000 * config.precio_entrada_millon
                + salida_cobrada / 1_000_000 * config.precio_salida_millon
            )
            self.last_costo_estimado = round((self.last_costo_estimado or 0) + costo, 6)

    @staticmethod
    def _registrar_detecciones(titulo: str, detecciones: list) -> None:
        """Una línea por grupo: qué es, qué tan seguro, qué vio y qué descartó."""
        logger.info(f"🧾 [Vision AI] {titulo}: {len(detecciones)} grupos")
        for n, d in enumerate(detecciones, start=1):
            linea = f"   {n:>2}. {d['objeto']:<18} {d['confianza']:.2f}"
            if d.get("rasgos"):
                linea += f" · vio: {d['rasgos']}"
            if d.get("descartados"):
                linea += f" · descartó: {', '.join(d['descartados'])}"
            v = d.get("verificacion")
            if v:
                linea += f" · verificación: {'CAMBIÓ de ' + repr(v['propuesto']) if v['cambio'] else 'confirmó'} ({v['confianza']:.2f})"
            if not d.get("caja"):
                linea += " · SIN CAJA"
            logger.info(linea)

    @staticmethod
    def _necesita_verificacion(det: dict) -> bool:
        """Dudoso: confianza baja, o es un producto que se confunde con otros, o no tiene ficha."""
        if not det.get("caja"):
            return False
        cands = candidatos(det["objeto"], det.get("descartados") or [])
        return det["confianza"] < VISION_UMBRAL_CONFIANZA or len(cands) != 1

    @staticmethod
    def _recortar(original: Image.Image, caja: dict) -> bytes:
        """Recorte del grupo en la foto ORIGINAL (más detalle que la imagen reducida), con un poco de contexto."""
        x1, y1, x2, y2 = caja["x1"], caja["y1"], caja["x2"], caja["y2"]
        mx, my = (x2 - x1) * MARGEN_RECORTE, (y2 - y1) * MARGEN_RECORTE
        caja_px = (
            max(0, int(x1 - mx)), max(0, int(y1 - my)),
            min(original.width, int(x2 + mx)), min(original.height, int(y2 + my)),
        )
        recorte = original.crop(caja_px)
        recorte.thumbnail((LADO_RECORTE, LADO_RECORTE), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        recorte.save(buffer, format="JPEG", quality=CALIDAD_JPEG)
        return buffer.getvalue()

    def _verificar_recortes(self, config: ConfigModelo, image_path: str, detecciones: list) -> list:
        """
        Muestra a Gemini, en una sola llamada, un recorte de cada grupo dudoso junto con las
        fichas de sus candidatos, y aplica lo que decida. Si algo falla, se quedan las
        detecciones originales: la verificación nunca debe tumbar el análisis.
        """
        dudosas = sorted(
            (i for i, d in enumerate(detecciones) if self._necesita_verificacion(d)),
            key=lambda i: detecciones[i]["confianza"],
        )[:VISION_MAX_RECORTES]
        if not dudosas:
            logger.info("🔎 [Vision AI] Verificación: ningún grupo dudoso, no hace falta segunda opinión")
            self.last_verificacion = {"recortes": 0, "cambios": 0, "eliminados": 0}
            return detecciones
        logger.info(f"🔎 [Vision AI] Verificando {len(dudosas)} grupos dudosos con recortes en alta resolución…")

        try:
            with Image.open(image_path) as abierta:
                original = ImageOps.exif_transpose(abierta)
                if original.mode != "RGB":
                    original = original.convert("RGB")
                partes, recortes = [], []
                depuracion = _carpeta_depuracion()
                marca = time.strftime("%Y%m%d-%H%M%S")
                for numero, i in enumerate(dudosas, start=1):
                    d = detecciones[i]
                    cands = candidatos(d["objeto"], d.get("descartados") or []) or [d["objeto"]]
                    recortes.append({"numero": numero, "propuesto": d["objeto"], "candidatos": cands})
                    datos = self._recortar(original, d["caja"])
                    partes += [f"Recorte {numero}:", {"mime_type": "image/jpeg", "data": datos}]

                    with Image.open(io.BytesIO(datos)) as r:
                        ancho, alto = r.size
                    aviso = "  ⚠️ muy pequeño para ver texturas" if max(ancho, alto) < LADO_RECORTE_MINIMO else ""
                    logger.info(
                        f"   Recorte {numero} = grupo n.º {i + 1} '{d['objeto']}' ({d['confianza']:.2f}) · "
                        f"{ancho}x{alto} px · candidatos: {', '.join(cands)}{aviso}"
                    )
                    if depuracion:
                        with open(os.path.join(depuracion, f"{marca}_recorte{numero:02d}_{d['objeto'].replace(' ', '_')}.jpg"), "wb") as f:
                            f.write(datos)

            inicio = time.perf_counter()
            respuesta = self.client.models.generate_content(
                model=config.nombre_modelo,
                contents=[*partes, prompt_verificacion(recortes)],
                config=types.GenerateContentConfig(
                    temperature=0.0, max_output_tokens=config.max_output_tokens,
                ),
            )
            self._leer_consumo(respuesta, config, time.perf_counter() - inicio)
            texto = self._extraer_texto(respuesta)
            if depuracion:
                with open(os.path.join(depuracion, f"{marca}_verificacion.txt"), "w", encoding="utf-8") as f:
                    f.write("=== PROMPT ===\n" + prompt_verificacion(recortes) + "\n\n=== RESPUESTA ===\n" + texto)
                logger.info(f"🗂️ [Vision AI] Recortes y respuesta guardados en {depuracion} (prefijo {marca})")
            veredictos = self._extraer_json_seguro(texto)
            if veredictos is None:
                logger.warning(f"⚠️ [Vision AI] La verificación respondió algo que no es JSON: {texto[:300]}")
                veredictos = []
        except Exception as error:
            logger.warning(f"⚠️ [Vision AI] La verificación de recortes falló; se usan las detecciones originales: {error}")
            self.last_verificacion = {"recortes": len(dudosas), "error": str(error)[:200]}
            return detecciones

        return self._aplicar_veredictos(detecciones, dudosas, veredictos)

    def _aplicar_veredictos(self, detecciones: list, dudosas: list, veredictos: list) -> list:
        cambios, eliminar = 0, set()
        for v in veredictos:
            if not isinstance(v, dict):
                continue
            try:
                numero = int(v.get("recorte"))
                confianza = float(v.get("confianza", 0))
            except (TypeError, ValueError):
                continue
            if not 1 <= numero <= len(dudosas) or not v.get("objeto"):
                continue
            i = dudosas[numero - 1]
            det = detecciones[i]
            propuesto = det["objeto"]
            resultado = str(v["objeto"]).strip().lower()
            razon = str(v.get("razon") or "")[:200] or None

            if resultado in ("no_es_producto", "no es producto", "ninguno") and confianza >= CONFIANZA_PARA_CAMBIAR:
                eliminar.add(i)
                logger.info(f"🔎 [Vision AI] Recorte {numero}: '{propuesto}' no es un producto ({razon})")
                continue

            resultado = normalizar_nombre_producto(resultado)
            cambio = resultado != propuesto and confianza >= CONFIANZA_PARA_CAMBIAR
            if resultado != propuesto and not cambio:
                logger.info(f"   Recorte {numero}: ve '{resultado}' pero solo con {confianza:.2f}; se mantiene '{propuesto}' ({razon})")
            elif not cambio:
                logger.info(f"   Recorte {numero}: confirma '{propuesto}' ({confianza:.2f}) · {razon}")
            det["verificacion"] = {"propuesto": propuesto, "resultado": resultado, "confianza": round(confianza, 4),
                                   "razon": razon, "cambio": cambio}
            if cambio:
                cambios += 1
                det["objeto"] = resultado
                det["confianza"] = round(confianza, 4)
                logger.info(f"🔎 [Vision AI] Recorte {numero}: '{propuesto}' → '{resultado}' ({razon})")
            elif resultado == propuesto:
                det["confianza"] = round(max(det["confianza"], confianza), 4)

        self.last_verificacion = {"recortes": len(dudosas), "cambios": cambios, "eliminados": len(eliminar)}
        logger.info(f"🔎 [Vision AI] Verificación: {len(dudosas)} recortes, {cambios} cambios, {len(eliminar)} no eran productos")
        return [d for i, d in enumerate(detecciones) if i not in eliminar]

    @staticmethod
    def _extraer_texto(respuesta) -> str:
        if not respuesta.candidates:
            raise ErrorModeloVision(
                "El modelo no devolvió respuesta (posible bloqueo de seguridad)."
            )

        candidato = respuesta.candidates[0]
        texto = "".join(
            parte.text for parte in candidato.content.parts if getattr(parte, "text", None)
        ).strip()
        logger.debug(f"[Vision AI] Respuesta: {texto}")

        if getattr(candidato, "finish_reason", None) == 2:
            raise ErrorModeloVision(
                "La respuesta del modelo se cortó. Aumenta max_output_tokens "
                "en la configuración del modelo."
            )
        return texto

    @staticmethod
    def _extraer_json_seguro(texto: str) -> Optional[list]:
        limpio = re.sub(r"^```(?:json)?|```$", "", texto.strip(), flags=re.MULTILINE).strip()

        for candidato in (limpio, *re.findall(r"\[.*\]", limpio, re.DOTALL)):
            try:
                datos = json.loads(candidato)
                if isinstance(datos, list):
                    return datos
            except json.JSONDecodeError:
                continue
        return None

    def _formatear_detecciones(self, items: list, imagen: ImagenPreparada) -> list:
        detecciones = []
        for item in items:
            if not isinstance(item, dict) or not item.get("objeto"):
                continue

            caja = self._caja_en_pixeles(item, imagen)
            if caja is None:
                logger.warning(f"⚠️ [Vision AI] '{item.get('objeto')}' sin caja válida: {item}")

            descartados = item.get("descartados") if isinstance(item.get("descartados"), list) else []
            detecciones.append({
                "objeto": normalizar_nombre_producto(item["objeto"]),
                "confianza": round(float(item.get("confianza", 0.0)), 4),
                "caja": caja,
                "rasgos": str(item.get("rasgos") or "")[:200] or None,
                "descartados": [normalizar_nombre_producto(d) for d in descartados if isinstance(d, str)][:5],
            })
        return detecciones

    def _caja_en_pixeles(self, item: dict, imagen: ImagenPreparada) -> Optional[dict]:
        box = item.get("box_2d")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                ymin, xmin, ymax, xmax = (float(v) for v in box)
            except (TypeError, ValueError):
                return None
            return self._desde_normalizado(xmin, ymin, xmax, ymax, imagen)

        caja = item.get("caja")
        if isinstance(caja, dict):
            try:
                x1, y1, x2, y2 = (float(caja.get(k, 0)) for k in ("x1", "y1", "x2", "y2"))
            except (TypeError, ValueError):
                return None
            se_sale = max(x1, x2) > imagen.ancho_procesado or max(y1, y2) > imagen.alto_procesado
            if se_sale:
                return self._desde_normalizado(x1, y1, x2, y2, imagen)
            escala_x = imagen.ancho_original / imagen.ancho_procesado
            escala_y = imagen.alto_original / imagen.alto_procesado
            return self._limitar(x1 * escala_x, y1 * escala_y, x2 * escala_x, y2 * escala_y, imagen)

        return None

    def _desde_normalizado(
        self, xmin: float, ymin: float, xmax: float, ymax: float, imagen: ImagenPreparada
    ) -> Optional[dict]:
        return self._limitar(
            xmin / 1000 * imagen.ancho_original,
            ymin / 1000 * imagen.alto_original,
            xmax / 1000 * imagen.ancho_original,
            ymax / 1000 * imagen.alto_original,
            imagen,
        )

    @staticmethod
    def _limitar(x1: float, y1: float, x2: float, y2: float, imagen: ImagenPreparada) -> Optional[dict]:
        x1, x2 = sorted((x1, x2))
        y1, y2 = sorted((y1, y2))
        ancho, alto = imagen.ancho_original, imagen.alto_original
        caja = {
            "x1": max(0, min(int(round(x1)), ancho)),
            "y1": max(0, min(int(round(y1)), alto)),
            "x2": max(0, min(int(round(x2)), ancho)),
            "y2": max(0, min(int(round(y2)), alto)),
        }
        if caja["x2"]--caja["x1"] < 2 or caja["y2"] - caja["y1"] < 2:
            return None
        return caja
