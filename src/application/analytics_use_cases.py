import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types

from src.application.errors import ConfiguracionInvalida, DatosInvalidos, RecursoNoEncontrado
from src.core.logger import logger
from src.core.settings import get_config
from src.core.secretos import obtener_secreto
from src.core.timing import log_time
from src.domain.analytics_entities import RecomendacionInteligente, TendenciaProducto
from src.domain.consejos import (
    Consejo,
    DatosProducto,
    LineaCompraResumen,
    PlanSiembraResumen,
    ResultadoConsejos,
    clasificar_precio,
    generar_consejos,
)
from src.domain.costos_entities import calcular_plan_siembra
from src.ports.outbound.analytics_repository_port import AnalyticsRepositoryPort
from src.ports.outbound.inventory_repository_port import InventoryRepositoryPort
from src.ports.outbound.market_price_port import MarketPricePort

_config = get_config()

DIAS_PROYECCION = _config.DIAS_PROYECCION
DIAS_COSTOS = _config.DIAS_COSTOS
CONSEJOS_POR_LLAMADA = _config.CONSEJOS_POR_LLAMADA
LLAMADAS_EN_PARALELO = _config.LLAMADAS_EN_PARALELO

MOTIVOS_PERDIDA = {"MERMA", "VENCIMIENTO", "ROBO_PERDIDA"}
PRIORIDADES_A_RECOMENDAR = {"ALTA"}
PRIORIDADES_A_REDACTAR = {"ALTA", "MEDIA"}

class AnalyticsUseCases:
    def __init__(
        self,
        analytics_repo: AnalyticsRepositoryPort,
        inventory_repo: InventoryRepositoryPort,
        model_usage_repo=None,
        market_price_port: Optional[MarketPricePort] = None,
        gasto_repo=None,
        receta_repo=None,
    ):
        self.analytics_repo = analytics_repo
        self.inventory_repo = inventory_repo
        self.model_usage_repo = model_usage_repo
        self.market_price_port = market_price_port
        self.gasto_repo = gasto_repo
        self.receta_repo = receta_repo

        api_key = obtener_secreto("GEMINI_API_KEY", obligatorio=False) or os.getenv("GOOGLE_API_KEY")

    @log_time
    def generar_analisis_lote(
        self,
        lote_id: int,
        usuario_id: str,
        dias_ventana: int = 30,
        ciudad_sipsa_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if dias_ventana <= 0:
            raise DatosInvalidos("dias_ventana debe ser mayor que cero.")

        self._validar_lote_propio(lote_id, usuario_id)
        ciudad_referencia = self._resolver_ciudad(ciudad_sipsa_id)
        config = self._obtener_configuracion_modelo("analitica_v1")

        hoy = date.today()
        periodo_inicio = hoy - timedelta(days=dias_ventana - 1)
        inicio_anterior = periodo_inicio - timedelta(days=dias_ventana)
        fin_anterior = periodo_inicio - timedelta(days=1)
        inicio_costos = hoy - timedelta(days=DIAS_COSTOS)

        inventario_actual = self.inventory_repo.obtener_inventario_por_lote(lote_id)
        if not inventario_actual:
            raise RecursoNoEncontrado("No se encontró inventario activo para este lote.")

        movimientos = self.inventory_repo.obtener_movimientos_por_lote_desde(
            lote_id, desde=min(inicio_anterior, inicio_costos)
        )
        logger.info("Analizando lote=%s: %s productos, %s movimientos", lote_id, len(inventario_actual), len(movimientos))

        analisis: List[Dict[str, Any]] = []
        for inventario in inventario_actual:
            producto = self.inventory_repo.obtener_producto_por_id(inventario.producto_id)
            nombre = producto.nombre if producto else f"Producto {inventario.producto_id}"
            unidad = producto.unidad_medida if producto else "unidad"

            del_producto = [m for m in movimientos if m.producto_id == inventario.producto_id and m.creado_en]
            en_periodo = [m for m in del_producto if periodo_inicio <= m.creado_en.date() <= hoy]
            periodo_anterior = [m for m in del_producto if inicio_anterior <= m.creado_en.date() <= fin_anterior]

            metricas = self._calcular_metricas(en_periodo, periodo_anterior, inventario, dias_ventana)
            contexto_sipsa = self._obtener_contexto_sipsa(nombre, ciudad_referencia)
            self._guardar_precio_referencia(inventario.producto_id, ciudad_sipsa_id, contexto_sipsa)

            semaforo = clasificar_precio(
                contexto_sipsa.get("variacion_porcentual") if contexto_sipsa.get("estado_consulta") == "OK" else None
            )
            costo_unitario = self._costo_por_unidad(
                usuario_id, lote_id, inventario.producto_id, del_producto, inicio_costos
            )
            plan = None
            if float(inventario.cantidad_actual) <= 0 or (
                metricas["dias_agotamiento"] is not None and metricas["dias_agotamiento"] <= 5
            ):
                plan = self._plan_de_siembra(inventario.producto_id, usuario_id, metricas["demanda_diaria"])

            datos = DatosProducto(
                nombre=nombre,
                unidad=unidad,
                stock=float(inventario.cantidad_actual),
                dias_ventana=dias_ventana,
                ventas=metricas["ventas"],
                entradas=metricas["entradas"],
                perdidas=metricas["perdidas"],
                salidas_sin_clasificar=metricas["salidas_sin_clasificar"],
                demanda_diaria=metricas["demanda_diaria"],
                dias_agotamiento=metricas["dias_agotamiento"],
                ventas_con_precio=metricas["ventas_con_precio"],
                precio_venta_promedio=metricas["precio_venta_promedio"],
                peso_kg=getattr(producto, "peso_promedio_kg", None) if producto else None,
                precio_central_kg=contexto_sipsa.get("precio_promedio") if contexto_sipsa.get("estado_consulta") == "OK" else None,
                mercado=contexto_sipsa.get("mercado") if contexto_sipsa.get("mercado") not in (None, "Promedio de mercados reportados") else None,
                semaforo=semaforo,
                costo_por_unidad=costo_unitario,
                plan_siembra=plan,
            )
            analisis.append({
                "inventario": inventario,
                "nombre": nombre,
                "unidad": unidad,
                "metricas": metricas,
                "contexto_sipsa": contexto_sipsa,
                "semaforo": semaforo,
                "costo_unitario": costo_unitario,
                "resultado": generar_consejos(datos),
            })

        modelo_texto = "reglas"
        if config["redactar_con_ia"]:
            if self._pulir_con_ia(analisis, config, lote_id, usuario_id):
                modelo_texto = config["nombre_modelo"]

        ya_pendientes = self._recomendaciones_pendientes(usuario_id)
        resultados, recomendaciones_creadas = [], 0
        for a in analisis:
            tendencia_id = self._guardar_tendencia(a, lote_id, periodo_inicio, hoy, dias_ventana, modelo_texto)
            recomendaciones_creadas += self._guardar_recomendaciones(a, lote_id, usuario_id, ya_pendientes)
            resultados.append(self._resultado_producto(a, tendencia_id))

        logger.info(
            "Análisis completado. Lote=%s, productos=%s, recomendaciones nuevas=%s",
            lote_id, len(resultados), recomendaciones_creadas,
        )
        return {
            "mensaje": f"Análisis completado para {len(resultados)} productos.",
            "lote_id": lote_id,
            "periodo_inicio": str(periodo_inicio),
            "periodo_fin": str(hoy),
            "dias_analizados": dias_ventana,
            "tendencias_registradas": len(resultados),
            "recomendaciones_generadas": recomendaciones_creadas,
            "productos": resultados,
        }

    def _calcular_metricas(self, en_periodo, periodo_anterior, inventario, dias_ventana) -> Dict[str, Any]:
        def suma(movs, filtro) -> float:
            return sum(float(m.cantidad) for m in movs if filtro(m))

        es_venta = lambda m: m.tipo_movimiento == "SALIDA" and m.motivo_movimiento == "VENTA"
        ventas = suma(en_periodo, es_venta)
        ventas_anterior = suma(periodo_anterior, es_venta)
        perdidas = suma(en_periodo, lambda m: m.tipo_movimiento == "SALIDA" and m.motivo_movimiento in MOTIVOS_PERDIDA)
        entradas = suma(en_periodo, lambda m: m.tipo_movimiento == "ENTRADA")
        consumo_propio = suma(en_periodo, lambda m: m.motivo_movimiento == "CONSUMO_PROPIO")
        sin_clasificar = suma(en_periodo, lambda m: m.motivo_movimiento == "AJUSTE_CONTEO_IA")

        con_precio = [m for m in en_periodo if es_venta(m) and getattr(m, "precio_unitario", None) is not None]
        cantidad_con_precio = sum(float(m.cantidad) for m in con_precio)
        precio_promedio = (
            round(sum(float(m.cantidad) * float(m.precio_unitario) for m in con_precio) / cantidad_con_precio, 2)
            if cantidad_con_precio
            else None
        )

        demanda_diaria = ventas / dias_ventana
        stock = float(inventario.cantidad_actual)
        dias_agotamiento = round(stock / demanda_diaria, 1) if demanda_diaria > 0 else None

        if ventas_anterior > 0:
            tendencia = round((ventas - ventas_anterior) / ventas_anterior * 100, 2)
        else:
            tendencia = 100.0 if ventas > 0 else 0.0

        num_ventas = sum(1 for m in en_periodo if es_venta(m))
        confianza = "ALTA" if num_ventas >= 8 else "MEDIA" if num_ventas >= 3 else "BAJA"

        return {
            "ventas": ventas,
            "ventas_anterior": ventas_anterior,
            "perdidas": perdidas,
            "entradas": entradas,
            "consumo_propio": consumo_propio,
            "salidas_sin_clasificar": sin_clasificar,
            "ventas_con_precio": len(con_precio),
            "precio_venta_promedio": precio_promedio,
            "demanda_diaria": demanda_diaria,
            "demanda_proyectada": demanda_diaria * DIAS_PROYECCION,
            "dias_agotamiento": dias_agotamiento,
            "tendencia_porcentaje": tendencia,
            "confianza": confianza,
        }

    def _costo_por_unidad(self, usuario_id, lote_id, producto_id, movimientos, desde) -> Optional[float]:
        """Gastos del producto ÷ lo cosechado, en los últimos 90 días."""
        if not self.gasto_repo:
            return None
        try:
            categorias = self.gasto_repo.resumen(usuario_id, producto_id=producto_id, desde=desde)
            total_gastos = sum(c["total"] for c in categorias)
            cosechado = sum(
                float(m.cantidad) for m in movimientos
                if m.motivo_movimiento == "COSECHA" and m.creado_en.date() >= desde
            )
            if total_gastos > 0 and cosechado > 0:
                return round(total_gastos / cosechado, 2)
        except Exception as exc:
            logger.warning("No se pudo calcular el costo del producto %s: %s", producto_id, exc)
        return None

    def _plan_de_siembra(self, producto_id, usuario_id, demanda_diaria) -> Optional[PlanSiembraResumen]:
        """Qué comprar para sembrar lo suficiente para un mes de ventas."""
        if not self.receta_repo:
            return None
        try:
            receta = self.receta_repo.obtener_por_producto(producto_id, usuario_id)
            if not receta or not receta.insumos:
                return None
            if receta.rendimiento_por_unidad and demanda_diaria > 0:
                unidades = max(1, math.ceil(demanda_diaria * 30 / receta.rendimiento_por_unidad))
            else:
                unidades = 10
            plan = calcular_plan_siembra(receta, unidades)
            return PlanSiembraResumen(
                unidades=plan.unidades_a_sembrar,
                unidad_siembra=plan.unidad_siembra,
                compras=[LineaCompraResumen(c.insumo, c.comprar, c.presentacion, c.costo) for c in plan.compras],
                costo_total=plan.costo_total,
                produccion_estimada=plan.produccion_estimada,
                dias_hasta_cosecha=plan.dias_hasta_cosecha,
            )
        except Exception as exc:
            logger.warning("No se pudo calcular el plan de siembra del producto %s: %s", producto_id, exc)
            return None

    @staticmethod
    def _tuvo_actividad(a: Dict[str, Any]) -> bool:
        """Un producto sin movimientos en el periodo no tiene nada nuevo que redactar."""
        m = a["metricas"]
        return any(m[k] > 0 for k in ("ventas", "entradas", "perdidas", "salidas_sin_clasificar"))

    def _pulir_con_ia(self, analisis: List[Dict[str, Any]], config: dict, lote_id: int, usuario_id: str) -> bool:
        """
        Pide a la IA que reescriba los consejos con palabras más cercanas.
        La IA NO decide nada: recibe los consejos ya calculados y solo los redacta.

        Para gastar lo mínimo:
          - Solo productos con movimientos en el periodo, y solo consejos ALTA o MEDIA.
          - Varios consejos por llamada (las instrucciones se envían una vez, no una por producto).
          - Si son muchos, se dividen en grupos de 20 y se envían hasta 3 grupos a la vez.
        Si algo falla, se quedan los textos de las plantillas.
        """
        pendientes = [
            {"id": f"{i}.{j}", "titulo": c.titulo, "mensaje": c.mensaje, "accion": c.accion}
            for i, a in enumerate(analisis) if self._tuvo_actividad(a)
            for j, c in enumerate(a["resultado"].consejos) if c.prioridad in PRIORIDADES_A_REDACTAR
        ]
        if not pendientes:
            logger.info("Sin consejos para redactar con IA (no hubo actividad relevante).")
            return False

        grupos = [pendientes[i:i + CONSEJOS_POR_LLAMADA] for i in range(0, len(pendientes), CONSEJOS_POR_LLAMADA)]
        logger.info("Redactando %s consejos con IA en %s llamada(s).", len(pendientes), len(grupos))

        with ThreadPoolExecutor(max_workers=LLAMADAS_EN_PARALELO) as hilos:
            respuestas = list(hilos.map(lambda g: self._redactar_con_division(g, config, lote_id, usuario_id), grupos))

        reescritos = {r["id"]: r for grupo in respuestas for r in grupo}
        for i, a in enumerate(analisis):
            for j, consejo in enumerate(a["resultado"].consejos):
                nuevo = reescritos.get(f"{i}.{j}")
                if nuevo and all(isinstance(nuevo.get(k), str) and nuevo[k].strip() for k in ("titulo", "mensaje", "accion")):
                    consejo.titulo, consejo.mensaje, consejo.accion = nuevo["titulo"], nuevo["mensaje"], nuevo["accion"]
        return bool(reescritos)

    def _redactar_con_division(self, grupo: List[dict], config: dict, lote_id: int, usuario_id: str) -> List[dict]:
        """Si la respuesta de un grupo llega cortada o inválida, lo divide en dos y reintenta (una vez)."""
        resultado = self._redactar_grupo(grupo, config, lote_id, usuario_id)
        if resultado or len(grupo) <= 2:
            return resultado
        mitad = len(grupo) // 2
        logger.info("Reintentando %s consejos en dos grupos de %s y %s.", len(grupo), mitad, len(grupo) - mitad)
        return (self._redactar_grupo(grupo[:mitad], config, lote_id, usuario_id)
                + self._redactar_grupo(grupo[mitad:], config, lote_id, usuario_id))

    def _redactar_grupo(self, grupo: List[dict], config: dict, lote_id: int, usuario_id: str) -> List[dict]:
        """Una llamada a la IA para un grupo de consejos. Devuelve [] si falla."""
        prompt = (
            "Eres un asesor agrícola que habla con campesinos colombianos. Reescribe cada consejo "
            "con palabras sencillas y cálidas, tuteando, en máximo 2 frases cortas por campo.\n"
            "Reglas: NO cambies ninguna cifra, precio, cantidad ni nombre de producto. "
            "NO agregues datos nuevos. NO uses siglas ni palabras técnicas.\n"
            "Devuelve SOLO un arreglo JSON con la misma forma: "
            '[{"id": "...", "titulo": "...", "mensaje": "...", "accion": "..."}]\n\n'
            + json.dumps(grupo, ensure_ascii=False)
        )
        try:
            inicio = time.time()
            respuesta = self.client.models.generate_content(
                model=config["nombre_modelo"],
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=config["temperature"],
                    max_output_tokens=config["max_output_tokens"]
                ),
            )
            duracion = time.time() - inicio
            resultado = json.loads(self._limpiar_json(respuesta.text))

            uso = getattr(respuesta, "usage_metadata", None)
            self._registrar_telemetria(
                operacion="redactar_consejos_lote",
                modelo=config["nombre_modelo"],
                prompt_tokens=(getattr(uso, "prompt_token_count", 0) or 0) if uso else 0,
                output_tokens=(getattr(uso, "candidates_token_count", 0) or 0) if uso else 0,
                duracion=duracion,
                metadata={"lote_id": lote_id, "consejos": len(grupo)},
                usuario_id=usuario_id,
            )
            return resultado if isinstance(resultado, list) else []
        except Exception as exc:
            logger.warning("No se pudo redactar un grupo de %s consejos con IA: %s", len(grupo), exc)
            return []

    def _guardar_tendencia(self, a, lote_id, periodo_inicio, periodo_fin, dias_ventana, modelo_texto) -> Optional[int]:
        m, resultado = a["metricas"], a["resultado"]
        principal = resultado.principal
        tendencia = TendenciaProducto(
            id=None,
            producto_id=a["inventario"].producto_id,
            lote_id=lote_id,
            periodo_inicio=periodo_inicio,
            periodo_fin=periodo_fin,
            total_salidas=round(m["ventas"], 2),
            total_entradas=round(m["entradas"], 2),
            tendencia_porcentaje=m["tendencia_porcentaje"],
            demanda_promedio_diaria=round(m["demanda_diaria"], 2),
            demanda_proyectada=round(m["demanda_proyectada"], 2),
            dias_proyeccion=DIAS_PROYECCION,
            stock_actual=float(a["inventario"].cantidad_actual),
            dias_estimados_agotamiento=m["dias_agotamiento"],
            nivel_confianza=m["confianza"],
            metadata_clima_contexto={
                "metodo_pronostico": "promedio_ventas_ventana",
                "modelo_explicativo": modelo_texto,
                "contexto_sipsa": a["contexto_sipsa"],
                "analisis_ia": resultado.resumen,
                "recomendacion_ia": principal.texto if principal else "",
                "semaforo": asdict(a["semaforo"]),
                "consejos": [asdict(c) for c in resultado.consejos],
                "precio_venta_promedio": m["precio_venta_promedio"],
                "costo_por_unidad": a["costo_unitario"],
                "dias_analizados": dias_ventana,
                "total_ventas": round(m["ventas"], 2),
                "total_mermas": round(m["perdidas"], 2),
                "total_consumo_propio": round(m["consumo_propio"], 2),
                "total_ajustes_ia": round(m["salidas_sin_clasificar"], 2),
                "ventas_periodo_anterior": round(m["ventas_anterior"], 2),
            },
        )
        return self.analytics_repo.guardar_tendencia(tendencia).id

    def _recomendaciones_pendientes(self, usuario_id: str) -> set:
        """(tipo, producto_id) de las recomendaciones sin leer: no se repiten."""
        try:
            pendientes = self.analytics_repo.obtener_recomendaciones_por_usuario(usuario_id, True)
        except Exception:
            return set()
        claves = set()
        for r in pendientes:
            producto = getattr(r, "producto_id", None) or (r.datos_soporte or {}).get("producto_id")
            claves.add((r.tipo, producto))
        return claves

    def _guardar_recomendaciones(self, a, lote_id, usuario_id, ya_pendientes: set) -> int:
        creadas = 0
        producto_id = a["inventario"].producto_id
        for consejo in a["resultado"].consejos:
            if consejo.prioridad not in PRIORIDADES_A_RECOMENDAR or (consejo.tipo, producto_id) in ya_pendientes:
                continue
            self.analytics_repo.guardar_recomendacion(RecomendacionInteligente(
                id=None,
                usuario_id=usuario_id,
                tipo=consejo.tipo,
                titulo=consejo.titulo[:150],
                mensaje=consejo.mensaje,
                datos_soporte={
                    "producto_id": producto_id,
                    "lote_id": lote_id,
                    "accion": consejo.accion,
                    "stock_actual": float(a["inventario"].cantidad_actual),
                    "unidad_medida": a["unidad"],
                    "dias_agotamiento": a["metricas"]["dias_agotamiento"],
                    "demanda_diaria": round(a["metricas"]["demanda_diaria"], 2),
                    "precio_sipsa": a["contexto_sipsa"].get("precio_promedio"),
                    "semaforo": a["semaforo"].color,
                },
                leido=False,
                producto_id=producto_id,
                lote_id=lote_id,
                prioridad=consejo.prioridad,
            ))
            ya_pendientes.add((consejo.tipo, producto_id))
            creadas += 1
        return creadas

    @staticmethod
    def _resultado_producto(a, tendencia_id) -> Dict[str, Any]:
        m, sipsa, principal = a["metricas"], a["contexto_sipsa"], a["resultado"].principal
        return {
            "producto_id": a["inventario"].producto_id,
            "producto": a["nombre"],
            "stock_actual": float(a["inventario"].cantidad_actual),
            "ventas_periodo": round(m["ventas"], 2),
            "demanda_diaria": round(m["demanda_diaria"], 2),
            "demanda_proyectada_7_dias": round(m["demanda_proyectada"], 2),
            "dias_estimados_agotamiento": m["dias_agotamiento"],
            "tendencia_porcentaje": m["tendencia_porcentaje"],
            "nivel_confianza": m["confianza"],
            "precio_sipsa": sipsa.get("precio_promedio"),
            "tendencia_mercado": sipsa.get("tendencia_mercado_nacional"),
            "sipsa_estado": sipsa.get("estado_consulta"),
            "semaforo": a["semaforo"].color,
            "consejo_principal": principal.texto if principal else None,
            "tendencia_id": tendencia_id,
        }

    def _obtener_configuracion_modelo(self, codigo_modelo: str = "analitica_v1") -> dict:
        config = self.analytics_repo.obtener_configuracion_modelo(codigo_modelo)
        if not config:
            raise ConfiguracionInvalida(f"No se encontró configuración activa para '{codigo_modelo}'.")
        nombre_modelo = config.get("nombre_modelo")
        if not nombre_modelo:
            raise ConfiguracionInvalida("La configuración del modelo no contiene 'nombre_modelo'.")
        parametros = config.get("parametros_extra") or {}
        return {
            "nombre_modelo": nombre_modelo,
            "temperature": float(parametros.get("temperature", 0.3)),
            "max_output_tokens": int(parametros.get("max_output_tokens", 8192)),
            "redactar_con_ia": bool(parametros.get("redactar_con_ia", False)),
        }

    def _resolver_ciudad(self, ciudad_sipsa_id: Optional[int]) -> Optional[str]:
        if not ciudad_sipsa_id:
            return None
        ciudad = self.analytics_repo.obtener_municipio_sipsa_por_id(ciudad_sipsa_id)
        if not ciudad:
            raise RecursoNoEncontrado(
                f"La ciudad con ID {ciudad_sipsa_id} no existe o no está activa en el catálogo SIPSA."
            )
        return ciudad

    @staticmethod
    def _contexto_sipsa_no_disponible(producto_nombre: str, motivo: str) -> dict:
        return {
            "producto_consultado": producto_nombre,
            "precio_promedio": None,
            "unidad_precio": None,
            "mercado": None,
            "fecha_referencia": None,
            "tendencia_mercado_nacional": "NO_DISPONIBLE",
            "fuente_oficial": "SIPSA-DANE",
            "estado_consulta": "NO_CONFIGURADO",
            "mensaje": motivo,
        }

    def _obtener_contexto_sipsa(self, producto_nombre: str, ciudad: Optional[str] = None) -> dict:
        if not self.market_price_port:
            return self._contexto_sipsa_no_disponible(producto_nombre, "No hay adaptador de precios SIPSA configurado.")
        try:
            return self.market_price_port.obtener_contexto_precio(producto_nombre, ciudad=ciudad)
        except Exception as exc:
            logger.error("Error consultando SIPSA. Producto=%s. Error=%s", producto_nombre, exc)
            return self._contexto_sipsa_no_disponible(producto_nombre, "Error consultando SIPSA-DANE.")

    def _guardar_precio_referencia(self, producto_id: int, ciudad_id: Optional[int], contexto_sipsa: dict) -> None:
        try:
            self.analytics_repo.guardar_precio_referencia(producto_id, ciudad_id, contexto_sipsa)
        except Exception as exc:
            logger.warning("No se pudo guardar el precio de referencia. Producto=%s. Error=%s", producto_id, exc)

    def _registrar_telemetria(
        self, operacion, modelo, prompt_tokens, output_tokens, duracion, metadata, usuario_id=None
    ) -> None:
        if not self.model_usage_repo:
            return
        try:
            self.model_usage_repo.registrar_consumo(
                usuario_id=usuario_id,
                operacion=operacion,
                modelo=modelo,
                proveedor="gemini",
                telemetry={
                    "prompt_tokens": prompt_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": prompt_tokens + output_tokens,
                    "calls": 1,
                },
                metadata={**(metadata or {}), "duration_seconds": round(duracion, 2)},
            )
        except Exception as exc:
            logger.error("Error registrando telemetría de IA: %s", exc)

    @staticmethod
    def _limpiar_json(texto: str) -> str:
        return texto.replace("```json", "").replace("```JSON", "").replace("```", "").strip()

    def _validar_lote_propio(self, lote_id: int, usuario_id: Optional[str]) -> None:
        if usuario_id and not self.inventory_repo.obtener_lote_finca_por_id(lote_id, usuario_id):
            raise RecursoNoEncontrado("Lote de finca no encontrado")

    def listar_ciudades_sipsa(self):
        return self.analytics_repo.obtener_ciudades_sipsa_activas()

    def obtener_tendencias(self, lote_id: int, usuario_id: Optional[str] = None):
        self._validar_lote_propio(lote_id, usuario_id)
        return self.analytics_repo.obtener_ultimas_tendencias_por_lote(lote_id)

    def obtener_recomendaciones(self, usuario_id: str, solo_no_leidas: bool = False):
        return self.analytics_repo.obtener_recomendaciones_por_usuario(usuario_id, solo_no_leidas)

    def leer_recomendacion(self, recomendacion_id: int, usuario_id: Optional[str] = None):
        if not self.analytics_repo.marcar_recomendacion_como_leida(recomendacion_id, usuario_id):
            raise RecursoNoEncontrado("La recomendación no existe.")
        return {"mensaje": "Recomendación marcada como leída"}

    def leer_todas_las_recomendaciones(self, usuario_id: str) -> dict:
        """Marca como leídas todas las recomendaciones pendientes del usuario, en una sola operación."""
        cantidad = self.analytics_repo.marcar_todas_como_leidas(usuario_id)
        if cantidad == 0:
            mensaje = "No tenías recomendaciones pendientes."
        else:
            mensaje = f"{cantidad} recomendaci{'ón marcada' if cantidad == 1 else 'ones marcadas'} como leída{'s' if cantidad != 1 else ''}."
        return {"mensaje": mensaje, "marcadas": cantidad}

    def obtener_datos_grafica_tendencias(self, lote_id: int, usuario_id: Optional[str] = None) -> dict:
        self._validar_lote_propio(lote_id, usuario_id)
        puntos = []
        for t in self.analytics_repo.obtener_ultimas_tendencias_por_lote(lote_id):
            meta = t.get("metadata_clima_contexto") or {}
            sipsa = meta.get("contexto_sipsa", {})
            dias = t.get("dias_estimados_agotamiento")
            puntos.append({
                "producto_id": t.get("producto_id"),
                "producto_nombre": t.get("producto_nombre"),
                "producto_unidad": t.get("producto_unidad"),
                "lote_id": t.get("lote_id"),
                "lote_nombre": t.get("lote_nombre"),
                "fecha_inicio": str(t.get("periodo_inicio")),
                "fecha_fin": str(t.get("periodo_fin")),
                "inventario_actual": float(t.get("stock_actual") or 0),
                "total_salidas": float(t.get("total_salidas") or 0),
                "total_entradas": float(t.get("total_entradas") or 0),
                "tendencia_porcentaje": float(t.get("tendencia_porcentaje") or 0),
                "demanda_diaria": float(t.get("demanda_promedio_diaria") or 0),
                "demanda_proyectada": float(t.get("demanda_proyectada") or 0),
                "dias_agotamiento": float(dias) if dias is not None else None,
                "nivel_confianza": t.get("nivel_confianza"),
                "precio_sipsa": sipsa.get("precio_promedio"),
                "tendencia_mercado": sipsa.get("tendencia_mercado_nacional", "NO_DISPONIBLE"),
                "semaforo": (meta.get("semaforo") or {}).get("color", "GRIS"),
                "calculado_en": str(t.get("calculado_en")) if t.get("calculado_en") else None,
            })
        return {"lote_id": lote_id, "total_registros": len(puntos), "serie_temporal": puntos}
