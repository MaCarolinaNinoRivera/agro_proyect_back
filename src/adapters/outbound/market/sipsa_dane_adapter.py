from __future__ import annotations

import difflib
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from statistics import mean
from typing import Any, Optional

from src.core.logger import logger
from src.core.settings import get_config
from src.ports.outbound.market_price_port import MarketPricePort

WSDL_POR_DEFECTO = get_config().SIPSA_WSDL_URL

OPERACIONES_SIPSA = (
    "promediosSipsaCiudad",
    "promediosSipsaSemanaMadr",
)

SIN_EQUIVALENTE_DANE = frozenset({
       "granada", "nispero", "rambutan", "mamoncillo chino", "achotillo", "mangostino", "mamoncillo",
   })

SINONIMOS_POR_DEFECTO = {
    "zapallo": "ahuyama",
    "auyama": "ahuyama",
    "calabaza": "ahuyama",
    "mazorca": "chocolo mazorca",
    "chocolo": "chocolo mazorca",
    "choclo": "chocolo mazorca",
    "maiz tierno": "chocolo mazorca",
    "cebolla larga": "cebolla junca",
    "cebolla de rama": "cebolla junca",
    "cebolla en rama": "cebolla junca",
    "cebolla cabezona": "cebolla cabezona blanca",
    "papa pastusa": "papa negra",
    "papa parda": "papa negra",
    "papa parda pastusa": "papa negra",
    "papa amarilla": "papa criolla",
    "guineo": "platano guineo",
    "platano verde": "platano harton verde",
    "platano harton": "platano harton verde",
    "arveja": "arveja verde en vaina",
    "pepino": "pepino cohombro",
    "cohombro": "pepino cohombro",
    "pepino de guiso": "pepino de rellenar",
    "pepino guiso": "pepino de rellenar",
    "pepino para guiso": "pepino de rellenar",
    "pepino para rellenar": "pepino de rellenar",
    "calabacin amarillo": "calabacin",
    "calabacin verde": "calabacin",
    "zucchini": "calabacin",
    "zuquini": "calabacin",
    "zukini": "calabacin",
    "mora": "mora de castilla",
    "papaya": "papaya maradol",
    "mango": "mango tommy",
    "tomate chonto": "tomate",
    "tomate larga vida": "tomate",
    "pimenton rojo": "pimenton",
    "aji pimenton": "pimenton",
    "mandioca": "yuca",
}

def _limpiar_nombre(texto: Any) -> str:
    """Quita marcas de SIPSA como el asterisco final ('Papa negra*')."""
    return " ".join(str(texto or "").replace("*", " ").split())

def _normalizar_texto(texto: Any) -> str:
    """Minúsculas, sin tildes, sin asteriscos y sin espacios repetidos."""
    texto = unicodedata.normalize("NFKD", _limpiar_nombre(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower()

def _a_fecha(valor: Any) -> Optional[date]:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None

def _a_entero(valor: Any) -> Optional[int]:
    """codProducto y regId llegan como Decimal del DANE."""
    try:
        return int(valor) if valor is not None else None
    except (TypeError, ValueError):
        return None

def _campo(registro: dict, *nombres: str) -> Any:
    """Primer campo no vacío entre varios nombres posibles."""
    for nombre in nombres:
        valor = registro.get(nombre)
        if valor not in (None, ""):
            return valor
    return None

class SipsaDaneAdapter(MarketPricePort):
    def __init__(
        self,
        wsdl_url: Optional[str] = None,
        timeout_segundos: int = 120,
        cache_ttl_segundos: int = 6 * 3600,
        umbral_estable_pct: float = 3.0,
        dias_comparacion: int = 7,
        dias_historial: int = 90,
        sinonimos: Optional[dict[str, str]] = None,
    ):
        self.wsdl_url = wsdl_url or WSDL_POR_DEFECTO
        self.timeout_segundos = timeout_segundos
        self.cache_ttl_segundos = cache_ttl_segundos
        self.umbral_estable_pct = umbral_estable_pct
        self.dias_comparacion = dias_comparacion
        self.dias_historial = dias_historial
        self.sinonimos = {
            _normalizar_texto(k): _normalizar_texto(v)
            for k, v in {**SINONIMOS_POR_DEFECTO, **(sinonimos or {})}.items()
        }

        self._client = None
        self._indice: dict[str, list[dict]] = {}
        self._operacion: Optional[str] = None
        self._expira_en = 0.0

        self._lock_descarga = threading.Lock()
        self._refrescando = False

    def _obtener_cliente(self):
        if self._client is None:
            from zeep import Client, Settings
            from zeep.transports import Transport

            transport = Transport(
                timeout=self.timeout_segundos,
                operation_timeout=self.timeout_segundos,
            )
            self._client = Client(
                self.wsdl_url,
                transport=transport,
                settings=Settings(strict=False, xml_huge_tree=True),
            )
        return self._client

    @staticmethod
    def _normalizar_registro(registro: dict) -> Optional[dict]:
        nombre = _campo(registro, "nombreProducto", "artiNombre", "producto")
        precio = _campo(registro, "precioPromedio", "promedioKg", "promedio")
        fecha = _a_fecha(
            _campo(
                registro,
                "fechaCaptura",
                "fechaIni",
                "fechaMesIni",
                "fechaCreacion",
            )
        )

        if not nombre or precio is None or fecha is None:
            return None

        try:
            precio = float(precio)
        except (TypeError, ValueError):
            return None

        if precio <= 0:
            return None

        nombre_limpio = _limpiar_nombre(nombre)
        if not nombre_limpio:
            return None

        mercado = _campo(registro, "ciudad", "fuenNombre", "mercado")
        publicacion = _campo(registro, "fechaCreacion")

        return {
            "producto": nombre_limpio,
            "producto_norm": _normalizar_texto(nombre_limpio),
            "mercado": str(mercado).strip() if mercado else None,
            "fecha": fecha,
            "precio": precio,
            "cod_producto": _a_entero(_campo(registro, "codProducto", "artiId")),
            "reg_id": _a_entero(_campo(registro, "regId")),
            "fecha_publicacion": publicacion if isinstance(publicacion, datetime) else None,
        }

    def descargar_del_servicio(self) -> tuple[list[dict], str]:
        """
        Descarga TODO lo que entrega el servicio SOAP, sin caché ni índice.
        La usa la tarea nocturna, que guarda los registros en la base.
        """
        return SipsaDaneAdapter._descargar_registros(self)

    def _descargar_registros(self) -> tuple[list[dict], str]:
        from zeep.helpers import serialize_object

        cliente = self._obtener_cliente()
        errores = []

        for operacion in OPERACIONES_SIPSA:
            try:
                inicio = time.time()
                logger.info("Invocando operación SOAP SIPSA: '%s' contra WSDL: %s", operacion, self.wsdl_url)
                crudo = getattr(cliente.service, operacion)()
                registros = serialize_object(crudo) or []

                if isinstance(registros, dict):
                    registros = [registros]

                if registros:
                    logger.info("--- MUESTRA DE DATOS CRUDOS DEL DANE (Primeros 3 registros) ---")
                    for idx, muestra in enumerate(registros[:3]):
                        logger.info("Registro #%d: %s", idx + 1, muestra)

                normalizados = [
                    r
                    for r in (self._normalizar_registro(dict(x)) for x in registros)
                    if r is not None
                ]
                del registros, crudo

                logger.info(
                    "SIPSA %s: %s registros válidos en %.1f s",
                    operacion,
                    len(normalizados),
                    time.time() - inicio,
                )

                if normalizados:
                    return normalizados, operacion

                errores.append(f"{operacion}: sin registros válidos")

            except Exception as exc:
                errores.append(f"{operacion}: {exc}")
                logger.warning(
                    "Falló la operación SIPSA %s: %s", operacion, str(exc)
                )

        raise RuntimeError("; ".join(errores))

    def _construir_indice(self, registros: list[dict]) -> dict[str, list[dict]]:
        """Conserva solo el historial reciente e indexa por producto."""
        fecha_max = max(r["fecha"] for r in registros)
        limite = fecha_max - timedelta(days=self.dias_historial)

        indice: dict[str, list[dict]] = {}
        mercados_detectados = set()

        for r in registros:
            if r["fecha"] >= limite:
                indice.setdefault(r["producto_norm"], []).append(r)
                if r["mercado"]:
                    mercados_detectados.add(r["mercado"])

        logger.info("--- MERCADOS (CIUDADES) DETECTADOS EN EL DANE ---")
        logger.info("Total de mercados únicos: %d", len(mercados_detectados))
        logger.info("Ejemplos de mercados: %s", sorted(list(mercados_detectados))[:15])

        total = sum(len(v) for v in indice.values())
        logger.info(
            "SIPSA indexado: %s productos, %s registros (desde %s)",
            len(indice),
            total,
            limite.isoformat(),
        )
        return indice

    def _refrescar(self) -> None:
        """Descarga, indexa y reemplaza la caché. Solo una descarga a la vez."""
        with self._lock_descarga:
            if self._indice and time.time() < self._expira_en:
                return
            try:
                registros, operacion = self._descargar_registros()
                indice = self._construir_indice(registros)
                self._indice = indice
                self._operacion = operacion
                self._expira_en = time.time() + self.cache_ttl_segundos
            finally:
                self._refrescando = False

    def _refrescar_en_segundo_plano(self) -> None:
        def _tarea():
            try:
                self._refrescar()
            except Exception as exc:
                logger.warning("No se pudo refrescar SIPSA en segundo plano: %s", str(exc))

        threading.Thread(target=_tarea, name="sipsa-refresh", daemon=True).start()

    def precargar_en_segundo_plano(self) -> None:
        """Calienta la caché sin bloquear (llamar al iniciar la app)."""
        if not self._refrescando:
            self._refrescando = True
            logger.info("Precargando datos SIPSA-DANE en segundo plano...")
            self._refrescar_en_segundo_plano()

    def _obtener_indice(self) -> tuple[dict[str, list[dict]], str]:
        if self._indice and time.time() < self._expira_en:
            return self._indice, self._operacion

        if self._indice:
            if not self._refrescando:
                self._refrescando = True
                self._refrescar_en_segundo_plano()
            return self._indice, self._operacion

        self._refrescar()
        if not self._indice:
            raise RuntimeError("SIPSA no devolvió datos.")
        return self._indice, self._operacion

    def _buscar_producto(
        self,
        nombres: list[str],
        producto_nombre: str,
    ) -> tuple[Optional[str], list[str], Optional[str]]:
        """
        Retorna (nombre_normalizado_elegido, variantes_similares, sinonimo_usado).

        1. Coincidencia exacta.
        2. Nombre regional conocido ("zapallo" -> "ahuyama").
        3. Nombres SIPSA que contienen todas las palabras de la consulta
           ("papa" -> "papa negra", "papa criolla").
        4. Coincidencia difusa (errores de digitación).
        """
        consulta = _normalizar_texto(producto_nombre)
        if not consulta:
            return None, [], None

        if consulta in nombres:
            return consulta, [], None

        if consulta in SIN_EQUIVALENTE_DANE:
               return None, [], None

        destino = self.sinonimos.get(consulta)
        if destino and destino in nombres:
            return destino, [], consulta

        palabras = consulta.split()
        candidatos = [
            n for n in nombres if all(p in n.split() for p in palabras)
        ]

        if candidatos:
            candidatos.sort(
                key=lambda n: difflib.SequenceMatcher(None, consulta, n).ratio(),
                reverse=True,
            )
            return candidatos[0], candidatos[1:6], None

        difusos = difflib.get_close_matches(consulta, nombres, n=4, cutoff=0.75)
        if difusos:
            return difusos[0], difusos[1:], None

        return None, [], None

    def obtener_contexto_precio(
        self,
        producto_nombre: str,
        ciudad: Optional[str] = None,
    ) -> dict:
        contexto = {
            "producto_consultado": producto_nombre,
            "producto_sipsa": None,
            "equivalencia_regional": None,
            "variantes_similares": [],
            "precio_promedio": None,
            "unidad_precio": "COP/kg",
            "mercado": None,
            "mercados_incluidos": [],
            "fecha_referencia": None,
            "precio_referencia_anterior": None,
            "fecha_referencia_anterior": None,
            "variacion_porcentual": None,
            "tendencia_mercado_nacional": "NO_DISPONIBLE",
            "fuente_oficial": "SIPSA-DANE",
            "operacion_sipsa": None,
            "estado_consulta": "SIN_DATOS",
            "mensaje": "",
        }

        try:
            indice, operacion = self._obtener_indice()
        except Exception as exc:
            logger.warning("SIPSA no disponible: %s", str(exc))
            contexto["estado_consulta"] = "ERROR_SERVICIO"
            contexto["mensaje"] = (
                "El servicio SOAP de SIPSA-DANE no respondió. "
                "No hay precios de referencia para este análisis."
            )
            return contexto

        contexto["operacion_sipsa"] = operacion

        nombre_norm, variantes, sinonimo = self._buscar_producto(
            list(indice), producto_nombre
        )

        if not nombre_norm:
            contexto["estado_consulta"] = "SIN_COINCIDENCIA"
            contexto["mensaje"] = (
                f"SIPSA no reporta un producto equivalente a "
                f"'{producto_nombre}'."
            )
            return contexto

        serie = indice[nombre_norm]
        contexto["producto_sipsa"] = serie[0]["producto"]
        contexto["variantes_similares"] = [indice[v][0]["producto"] for v in variantes]
        if sinonimo:
            contexto["equivalencia_regional"] = (
                f"'{producto_nombre}' se reporta en SIPSA como "
                f"'{contexto['producto_sipsa']}'."
            )

        filtrado_por_ciudad = False
        if ciudad:
            ciudad_norm = _normalizar_texto(ciudad)
            filtrada = [
                r
                for r in serie
                if r["mercado"] and ciudad_norm in _normalizar_texto(r["mercado"])
            ]
            if filtrada:
                serie = filtrada
                filtrado_por_ciudad = True
            else:
                contexto["mensaje"] = (
                    f"Sin datos para '{ciudad}'; se usa el promedio "
                    "de los mercados reportados. "
                )

        fecha_ref = max(r["fecha"] for r in serie)
        registros_ref = [r for r in serie if r["fecha"] == fecha_ref]
        precio_actual = mean(r["precio"] for r in registros_ref)
        mercados = sorted({r["mercado"] for r in registros_ref if r["mercado"]})

        contexto["precio_promedio"] = round(precio_actual, 2)
        contexto["fecha_referencia"] = fecha_ref.isoformat()
        contexto["mercados_incluidos"] = mercados[:10]
        contexto["mercado"] = (
            ", ".join(mercados[:3])
            if filtrado_por_ciudad and mercados
            else "Promedio de mercados reportados"
        )

        limite = fecha_ref - timedelta(days=self.dias_comparacion)
        fechas_anteriores = [r["fecha"] for r in serie if r["fecha"] <= limite]

        if fechas_anteriores:
            fecha_ant = max(fechas_anteriores)
            precio_ant = mean(r["precio"] for r in serie if r["fecha"] == fecha_ant)
            variacion = round((precio_actual - precio_ant) / precio_ant * 100, 2)

            if variacion > self.umbral_estable_pct:
                tendencia = "SUBE"
            elif variacion < -self.umbral_estable_pct:
                tendencia = "BAJA"
            else:
                tendencia = "ESTABLE"

            contexto.update(
                precio_referencia_anterior=round(precio_ant, 2),
                fecha_referencia_anterior=fecha_ant.isoformat(),
                variacion_porcentual=variacion,
                tendencia_mercado_nacional=tendencia,
            )
        else:
            contexto["mensaje"] += (
                "No hay suficiente historial en SIPSA para calcular tendencia. "
            )

        contexto["estado_consulta"] = "OK"
        contexto["mensaje"] = (
            contexto["mensaje"]
            + "Precio mayorista en centrales de abasto; no equivale al "
            "precio de venta en finca."
        ).strip()

        return contexto
