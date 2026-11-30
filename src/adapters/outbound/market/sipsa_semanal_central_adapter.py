import math
import threading
import time
import unicodedata
from datetime import date, timedelta
from statistics import mean
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.adapters.outbound.market.sipsa_base_datos_adapter import SipsaBaseDatosAdapter
from src.adapters.outbound.market.sipsa_dane_adapter import SipsaDaneAdapter, _normalizar_texto
from src.core.logger import logger
from src.core.settings import get_config

_config = get_config()
SEMANAS_EN_MEMORIA = _config.SIPSA_SEMANAS_EN_MEMORIA
DIAS_MAXIMOS_DESACTUALIZADO = _config.SIPSA_DIAS_MAXIMOS_DESACTUALIZADO
OPERACION = "boletin_semanal_central"
SEMANAS_RECIENTES_CERCANA = 8

def _distancia_km(a: tuple, b: tuple) -> float:
    """Distancia en línea recta entre dos puntos (latitud, longitud), en km."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))

def _clave_ciudad(ciudad) -> str:
    """'BOGOTÁ, D.C.' · 'Bogotá' · 'Pasto (Nariño)' → 'bogota' · 'pasto'"""
    t = unicodedata.normalize("NFKD", str(ciudad or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t.split(",")[0].split("(")[0].strip()

class SipsaSemanalCentralAdapter(SipsaDaneAdapter):
    def __init__(self, engine=None, cache_minutos: int = 30, **kwargs):
        super().__init__(**kwargs)
        self.engine = engine or get_engine()
        self.cache_segundos = cache_minutos * 60
        self._datos: list[dict] = []
        self._cargado_en = 0.0
        self._lock = threading.Lock()
        self._respaldo: Optional[SipsaBaseDatosAdapter] = None
        self._coordenadas: dict[str, tuple] = {}

    def _cargar(self) -> list[dict]:
        with self._lock:
            if self._datos and time.time() - self._cargado_en < self.cache_segundos:
                return self._datos
            inicio = time.time()
            with self.engine.connect() as c:
                filas = c.execute(text("""
                    SELECT semana_inicio, semana_fin, mercado_norm, mercado, ciudad, central, producto, producto_norm,
                           precio_medio::float AS precio, precio_minimo::float AS minimo, precio_maximo::float AS maximo
                    FROM mercado.precios_semanales_central
                    WHERE semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - :dias
                """), {"dias": SEMANAS_EN_MEMORIA * 7}).mappings().all()
                coordenadas = c.execute(text("""
                    SELECT g.ciudad, g.latitud::float AS lat, g.longitud::float AS lon FROM mercado.ciudades_geo g
                """)).mappings().all()
            self._datos = [{**f, "ciudad_clave": _clave_ciudad(f["ciudad"])} for f in filas]
            self._coordenadas = {_clave_ciudad(g["ciudad"]): (g["lat"], g["lon"]) for g in coordenadas}
            self._cargado_en = time.time()
            logger.info("Precios semanales por central en memoria: %s registros (%.1f s)", len(self._datos), time.time() - inicio)
            return self._datos

    def precargar_en_segundo_plano(self) -> None:
        """Al arrancar la app: carga en memoria la tabla semanal (no descarga el servicio SOAP)."""
        def _tarea():
            try:
                self._cargar()
            except Exception as exc:
                logger.warning("No se pudieron precargar los precios semanales: %s", exc)
        threading.Thread(target=_tarea, name="precios-semanales", daemon=True).start()

    def _respaldo_diario(self) -> SipsaBaseDatosAdapter:
        if self._respaldo is None:
            self._respaldo = SipsaBaseDatosAdapter()
        return self._respaldo

    def _buscar(self, nombres: list[str], producto: str):
        """La búsqueda del adaptador SIPSA, y si el sinónimo no está exacto, busca con el sinónimo."""
        encontrado, variantes, sinonimo = self._buscar_producto(nombres, producto)
        if encontrado:
            return encontrado, variantes, sinonimo
        destino = self.sinonimos.get(_normalizar_texto(producto))
        if destino:
            encontrado, variantes, _ = self._buscar_producto(nombres, destino)
            if encontrado:
                return encontrado, variantes, _normalizar_texto(producto)
        return None, [], None

    def _central_mas_cercana(self, con_producto: list[dict], clave_ciudad: str) -> Optional[dict]:
        """
        Entre las centrales que reportaron el producto en las últimas semanas, la más cercana a la
        ciudad del usuario. None si la ciudad no tiene coordenadas (se usará el promedio del país).
        """
        origen = self._coordenadas.get(clave_ciudad)
        if not origen or not con_producto:
            return None
        limite = max(d["semana_inicio"] for d in con_producto) - timedelta(weeks=SEMANAS_RECIENTES_CERCANA)
        mejor = None
        for d in con_producto:
            destino = self._coordenadas.get(d["ciudad_clave"])
            if not destino or d["semana_inicio"] < limite:
                continue
            km = _distancia_km(origen, destino)
            if mejor is None or km < mejor["km"]:
                mejor = {"mercado_norm": d["mercado_norm"], "km": km}
        if mejor is None:
            return None
        return {"mercado_norm": mejor["mercado_norm"], "distancia_km": int(round(mejor["km"]))}

    def obtener_contexto_precio(self, producto_nombre: str, ciudad: Optional[str] = None) -> dict:
        contexto = {
            "producto_consultado": producto_nombre, "producto_sipsa": None, "equivalencia_regional": None,
            "variantes_similares": [], "precio_promedio": None, "precio_minimo": None, "precio_maximo": None,
            "unidad_precio": "COP/kg", "mercado": None, "mercados_incluidos": [], "fecha_referencia": None,
            "semana_referencia": None, "precio_referencia_anterior": None, "fecha_referencia_anterior": None,
            "variacion_porcentual": None, "tendencia_mercado_nacional": "NO_DISPONIBLE",
            "fuente_oficial": "SIPSA-DANE (precios semanales por central mayorista)",
            "operacion_sipsa": OPERACION, "estado_consulta": "SIN_DATOS", "mensaje": "",
        }
        try:
            datos = self._cargar()
        except Exception as exc:
            logger.warning("No se pudieron leer los precios semanales (%s). Se usan los diarios.", exc)
            return self._respaldo_diario().obtener_contexto_precio(producto_nombre, ciudad=ciudad)
        ultima = max((d["semana_inicio"] for d in datos), default=None)
        if not ultima or (date.today() - ultima).days > DIAS_MAXIMOS_DESACTUALIZADO:
            logger.warning("Precios semanales desactualizados (última semana: %s). Se usan los diarios.", ultima)
            return self._respaldo_diario().obtener_contexto_precio(producto_nombre, ciudad=ciudad)

        clave = _clave_ciudad(ciudad) if ciudad else ""
        en_ciudad = [d for d in datos if clave and d["ciudad_clave"] == clave]
        serie, alcance, sinonimo, variantes = [], "", None, []
        if en_ciudad:
            productos_por_central: dict[str, set] = {}
            for d in en_ciudad:
                productos_por_central.setdefault(d["mercado_norm"], set()).add(d["producto_norm"])
            centrales = sorted(productos_por_central, key=lambda m: -len(productos_por_central[m]))
            for central in centrales:
                encontrado, variantes, sinonimo = self._buscar(sorted(productos_por_central[central]), producto_nombre)
                if encontrado:
                    serie = [d for d in en_ciudad if d["mercado_norm"] == central and d["producto_norm"] == encontrado]
                    alcance = "central" if central == centrales[0] else "otra_central"
                    break

        cercana = None
        if not serie:
            nombres = sorted({d["producto_norm"] for d in datos})
            encontrado, variantes, sinonimo = self._buscar(nombres, producto_nombre)
            if not encontrado:
                contexto["estado_consulta"] = "SIN_COINCIDENCIA"
                contexto["mensaje"] = f"El DANE no reporta precios mayoristas de '{producto_nombre}' en ninguna central."
                return contexto
            con_producto = [d for d in datos if d["producto_norm"] == encontrado]
            cercana = self._central_mas_cercana(con_producto, clave)
            if cercana:
                serie, alcance = [d for d in con_producto if d["mercado_norm"] == cercana["mercado_norm"]], "cercana"
            else:
                serie, alcance = con_producto, "pais"

        por_semana: dict = {}
        for d in serie:
            por_semana.setdefault(d["semana_inicio"], []).append(d)
        semanas = sorted(por_semana)
        actual = por_semana[semanas[-1]]
        precio = mean(d["precio"] for d in actual)
        minimos, maximos = [d["minimo"] for d in actual if d["minimo"]], [d["maximo"] for d in actual if d["maximo"]]
        mercados = sorted({d["mercado"] for d in actual})
        contexto.update(
            producto_sipsa=serie[0]["producto"],
            variantes_similares=sorted({d["producto"] for d in datos if d["producto_norm"] in variantes})[:5],
            precio_promedio=round(precio, 2),
            precio_minimo=round(min(minimos), 2) if minimos else None,
            precio_maximo=round(max(maximos), 2) if maximos else None,
            mercado=mercados[0] if alcance != "pais" else "Promedio de centrales del país",
            central_cercana=({"nombre": mercados[0], "distancia_km": cercana["distancia_km"]} if cercana else None),
            mercados_incluidos=mercados[:10],
            fecha_referencia=semanas[-1].isoformat(),
            semana_referencia=f"{semanas[-1]:%d/%m} al {actual[0]['semana_fin']:%d/%m/%Y}",
            estado_consulta="OK",
        )
        if sinonimo:
            contexto["equivalencia_regional"] = f"'{producto_nombre}' se reporta en SIPSA como '{contexto['producto_sipsa']}'."

        anteriores = [s for s in semanas if s <= semanas[-1] - timedelta(days=self.dias_comparacion)]
        if anteriores:
            s = anteriores[-1]
            previo = mean(d["precio"] for d in por_semana[s])
            variacion = round((precio - previo) / previo * 100, 2)
            contexto.update(precio_referencia_anterior=round(previo, 2), fecha_referencia_anterior=s.isoformat(),
                            variacion_porcentual=variacion,
                            tendencia_mercado_nacional="SUBE" if variacion > self.umbral_estable_pct
                            else "BAJA" if variacion < -self.umbral_estable_pct else "ESTABLE")
        else:
            contexto["mensaje"] += "No hay suficientes semanas para calcular la tendencia. "

        ciudad = ciudad.title() if ciudad and ciudad.isupper() else ciudad
        avisos = {"otra_central": f"No se reporta en la central principal de {ciudad}; se usa {contexto['mercado']}. ",
                  "cercana": (f"No se reporta en {ciudad}; se usa {contexto['mercado']}, la central más cercana que sí lo "
                              f"reporta (a unos {cercana['distancia_km']} km). " if cercana else ""),
                  "pais": (f"Sin datos en {ciudad}; se usa el promedio de las centrales del país. " if ciudad else "")}
        contexto["mensaje"] = (contexto["mensaje"] + avisos.get(alcance, "") +
                               "Precio mayorista semanal en central de abasto; no equivale al precio de venta en finca.").strip()
        return contexto
