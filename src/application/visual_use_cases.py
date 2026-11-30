import math
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from src.application.errors import DatosInvalidos, RecursoNoEncontrado

MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
NIVELES_INUSUAL = ((3.0, "MUY_INUSUAL"), (2.0, "INUSUAL"))

def _normalizar(t) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t or ""))
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).lower().split()).rstrip(" .,;")

def _r(x, n=1):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), n)

class VisualUseCases:
    def __init__(self, repositorio, pronosticos, buscar_producto: Callable[[list, str], tuple]):
        """
        pronosticos: PronosticosUseCases (resuelve la ciudad, la central y los productos del usuario).
        buscar_producto: la búsqueda del adaptador SIPSA ("cebolla larga" → "cebolla junca").
        """
        self.repo = repositorio
        self.pronosticos = pronosticos
        self._buscar = buscar_producto

    def productos(self, texto: Optional[str] = None) -> List[dict]:
        d = self.repo.productos()
        if texto:
            clave = _normalizar(texto)
            d = d[d.producto_norm.str.contains(clave, regex=False)]
        return [{"producto": r.producto_norm, "nombre": r.producto, "grupo": r.grupo, "centrales": int(r.centrales)}
                for r in d.itertuples()]

    def _resolver_producto(self, producto: str) -> str:
        if not producto or not producto.strip():
            raise DatosInvalidos("Indica un producto.")
        nombres = self.repo.productos().producto_norm.tolist()
        encontrado, _, _ = self._buscar(nombres, producto)
        if not encontrado:
            raise RecursoNoEncontrado(f"No hay precios recientes de '{producto}' en ninguna central.")
        return encontrado

    def mapa(self, producto: str) -> Dict[str, Any]:
        p = self._resolver_producto(producto)
        d = self.repo.ultimas_semanas(p, semanas=30)
        if d.empty:
            raise RecursoNoEncontrado(f"No hay precios recientes de '{producto}'.")
        d = d.sort_values(["mercado_norm", "semana_inicio"])
        d["lp"] = np.log(d.precio)
        d["cambio"] = d.groupby("mercado_norm").lp.diff()
        ultima = d.semana_inicio.max()
        actuales = d[d.semana_inicio == ultima]
        mediana = float(actuales.precio.median())

        centrales, sin_ubicacion = [], []
        for r in actuales.itertuples():
            historia = d[(d.mercado_norm == r.mercado_norm) & (d.semana_inicio < ultima)].cambio.dropna().tail(26)
            tipico = float(historia.std()) if len(historia) >= 8 else None
            z = (r.cambio / tipico) if tipico and not math.isnan(r.cambio) else None
            nivel = next((n for u, n in NIVELES_INUSUAL if z is not None and abs(z) >= u), "NORMAL") if z is not None else "SIN_HISTORIA"
            ultimas12 = d[d.mercado_norm == r.mercado_norm].cambio.dropna().tail(12)
            fila = {
                "mercado": r.mercado_norm, "nombre": r.mercado, "ciudad": r.ciudad, "central": r.central,
                "departamento": r.departamento, "codigo_departamento": r.codigo_departamento,
                "latitud": r.latitud, "longitud": r.longitud,
                "precio": _r(r.precio, 0), "minimo": _r(r.minimo, 0), "maximo": _r(r.maximo, 0),
                "vs_mediana_pct": _r((r.precio / mediana - 1) * 100),
                "cambio_semana_pct": _r((math.exp(r.cambio) - 1) * 100) if not math.isnan(r.cambio) else None,
                "cambio_tipico_pct": _r((math.exp(tipico) - 1) * 100) if tipico else None,
                "cambio_inusual_z": _r(z, 2), "nivel_cambio": nivel,
                "volatilidad_pct": _r((math.exp(ultimas12.std()) - 1) * 100) if len(ultimas12) >= 6 else None,
            }
            (centrales if r.latitud is not None and not math.isnan(r.latitud) else sin_ubicacion).append(fila)

        departamentos = {}
        for codigo, g in pd.DataFrame(centrales).groupby("codigo_departamento") if centrales else []:
            departamentos[codigo] = {
                "departamento": g.departamento.iloc[0], "centrales": int(len(g)),
                "precio_mediana": _r(g.precio.median(), 0), "vs_mediana_pct": _r((g.precio.median() / mediana - 1) * 100),
                "cambio_semana_pct": _r(g.cambio_semana_pct.median()),
                "inusuales": int(g.nivel_cambio.isin(["INUSUAL", "MUY_INUSUAL"]).sum()),
            }
        return {
            "producto": p, "nombre": actuales.producto.iloc[0],
            "semana": {"inicio": ultima, "fin": actuales.semana_fin.iloc[0]},
            "mediana_nacional": _r(mediana, 0), "unidad": "COP/kg",
            "centrales": sorted(centrales, key=lambda c: -(c["precio"] or 0)),
            "departamentos": departamentos, "sin_ubicacion": sin_ubicacion,
            "como_leerlo": {
                "vs_mediana_pct": "Cuánto más caro (+) o barato (−) que la mediana de las centrales del país.",
                "cambio_inusual_z": "Cuántas veces más grande es el cambio de esta semana que el cambio típico de esta central. "
                                    "Desde 2 es inusual; desde 3, muy inusual.",
                "volatilidad_pct": "Cuánto se mueve el precio de una semana a otra, en promedio, en las últimas 12 semanas.",
            },
            "aviso": "Son precios mayoristas en cada central. Una diferencia entre ciudades no siempre es una oportunidad: "
                     "llevar el producto cuesta transporte, tiempo y pérdidas.",
        }

    def _nombres_sipsa(self, productos: List[str], central: Optional[str], ciudad: Optional[str]) -> Dict[str, Optional[str]]:
        """Nombre SIPSA de cada producto del campesino, haya o no pronóstico para él.
        Busca en el mismo orden que el análisis de Tendencias: primero lo que reporta su central,
        luego su ciudad y al final el país. Así "cebolla larga" en Bogotá es "cebolla junca aquitania"
        (la que se vende en Corabastos) y no otra variante de otra región."""
        lugares = []
        if central:
            lugares.append(self.repo.nombres_productos(mercado=central))
        if ciudad:
            lugares.append(self.repo.nombres_productos(ciudad=ciudad))
        lugares.append(self.repo.productos().producto_norm.tolist())
        resultado: Dict[str, Optional[str]] = {}
        for p in productos:
            resultado[p] = None
            for nombres in lugares:
                if not nombres:
                    continue
                try:
                    encontrado, _, _ = self._buscar(nombres, p)
                except Exception:
                    encontrado = None
                if encontrado:
                    resultado[p] = encontrado
                    break
        return resultado

    def _mis_productos_sipsa(self, base: Dict[str, Any], solo_mios: bool, central: Optional[str]) -> List[tuple]:
        """(nombre del campesino, nombre SIPSA, datos del pronóstico) para cada producto del usuario.
        El pronóstico de la central elegida da el nombre SIPSA cuando existe; si esa central no tiene
        pronóstico del producto, el nombre se busca igual (puede haber precios aunque no haya pronóstico)."""
        lista = [x for x in base["productos"] if not solo_mios or x.get("es_mio", True)]
        sin_nombre = [x["producto"] for x in lista if not x.get("producto_sipsa")]
        resueltos = self._nombres_sipsa(sin_nombre, central, base.get("ciudad")) if sin_nombre else {}
        return [(x["producto"], x.get("producto_sipsa") or resueltos.get(x["producto"]), x) for x in lista]

    def _serie_con_respaldo(self, central: Optional[str], ciudad: str, producto: str,
                            desde: Optional[date], minimo: int) -> tuple:
        """
        (serie, alcance, referencia). En orden:
          1. la central elegida;
          2. OTRA central de la misma ciudad que sí reporta el producto (la que más semanas lo reportó):
             es una central concreta, así que tiene pronóstico;
          3. el promedio de las centrales de la ciudad (sin pronóstico: un promedio no se pronostica);
          4. la central MÁS CERCANA que sí reporta el producto (en km). Para un productor de Tunja,
             el precio de Bogotá le sirve más que un promedio de todo el país.
        referencia: la central usada en 2 o 4 ({mercado, nombre, ciudad, distancia_km}) o None.
        """
        serie = self.repo.serie(central, producto, desde) if central else pd.DataFrame()
        if len(serie) >= minimo:
            return serie, "central", None
        otra = self.repo.central_de_la_ciudad(ciudad, producto) if ciudad else None
        if otra and otra["mercado"] != central:
            serie_otra = self.repo.serie(otra["mercado"], producto, desde)
            if len(serie_otra) >= minimo:
                return serie_otra, "otra_central", otra
        serie_ciudad = self.repo.serie_ciudad(ciudad, producto, desde)
        if len(serie_ciudad) >= minimo:
            return serie_ciudad, "ciudad", None
        cercana = self.repo.central_mas_cercana(ciudad, producto) if ciudad else None
        if cercana and cercana["mercado"] != central:
            serie_cercana = self.repo.serie(cercana["mercado"], producto, desde)
            if len(serie_cercana) >= minimo:
                return serie_cercana, "cercana", cercana
        return serie, "central", None

    @staticmethod
    def _futuro(pron: pd.DataFrame, producto: str) -> list:
        """Los pronósticos (1, 2 y 4 semanas) de un producto, con su rango."""
        futuro = []
        if pron.empty:
            return futuro
        for r in pron[pron.producto == producto].sort_values("horizonte").itertuples():
            futuro.append({"semana": r.semana_objetivo, "horizonte": int(r.horizonte),
                           "precio_esperado": _r(r.precio_base * (1 + r.cambio_pct / 100), 0),
                           "precio_inferior": _r(r.precio_base * (1 + r.inferior_pct / 100), 0) if r.inferior_pct is not None else None,
                           "precio_superior": _r(r.precio_base * (1 + r.superior_pct / 100), 0) if r.superior_pct is not None else None,
                           "direccion": r.direccion, "alerta": bool(r.alerta),
                           "confiable": bool(getattr(r, "confiable", True)),
                           "semana_base": str(r.semana_base),
                           "razones": getattr(r, "razones", None) if isinstance(getattr(r, "razones", None), dict) else None})
        return futuro

    def calendario(self, usuario_id: str, productos: Optional[List[str]] = None, ciudad: Optional[str] = None,
                   mercado: Optional[str] = None) -> Dict[str, Any]:
        base = self.pronosticos.pronosticos(usuario_id, 1, None, True, ciudad, mercado, "lightgbm_semanal_central")
        central = next((m["mercado"] for m in base["mercados_disponibles"] if m["nombre"] == base["mercado"]), None)

        if productos:
            temp_elegidos = [(x, self._resolver_producto(x)) for x in productos]
            elegidos = [(nombre, p) for nombre, p in temp_elegidos if p]
        else:
            elegidos = [(nombre, p) for nombre, p, _ in self._mis_productos_sipsa(base, solo_mios=True, central=central) if p]

        filas = []
        for nombre, p in elegidos[:30]:
            serie, alcance, referencia = self._serie_con_respaldo(central, base["ciudad"], p, None, 104)
            if len(serie) < 104:
                serie, alcance, referencia = self.repo.serie_pais(p), "pais", None
            fila = {"producto": nombre, "producto_sipsa": p, "alcance": alcance, "referencia": referencia,
                    **_estacionalidad(serie)}
            filas.append(fila)
            
        return {"ciudad": base["ciudad"], "mercado": base["mercado"], "meses": MESES, "productos": filas,
                "como_leerlo": "Cada celda dice cuánto más caro (+) o barato (−) suele estar el producto ese mes, frente a "
                               "su precio promedio del año, con la historia desde 2016. La 'repetibilidad' dice en qué "
                               "porcentaje de los años ese mes quedó del mismo lado."}

    def destacados(self, usuario_id: str, alcance: str = "pais", mercado: Optional[str] = None) -> Dict[str, Any]:
        """Lo más destacado de la semana: en todo el país, en las centrales de la ciudad del usuario o en una central."""
        from src.application import destacados as d
        if alcance not in ("pais", "ciudad", "central"):
            raise DatosInvalidos("El alcance debe ser 'pais', 'ciudad' o 'central'.")
        base = self.pronosticos.pronosticos(usuario_id, 1, None, False, None, None, "lightgbm_semanal_central")
        disponibles = base.get("mercados_disponibles") or []
        ciudad, aviso, nombre_central = base.get("ciudad"), None, None
        if alcance == "central":
            elegida = next((m for m in disponibles if m["mercado"] == mercado), None) if mercado else None
            nombre_central = (elegida or {}).get("nombre") or mercado
            if not mercado:
                raise DatosInvalidos("Para ver una central, indica cuál (mercado).")
            mercados, minimo = [mercado], 1
        elif alcance == "ciudad" and disponibles:
            mercados, minimo = [m["mercado"] for m in disponibles], 1
        else:
            if alcance == "ciudad":
                aviso = "Tu ciudad no tiene centrales con datos: te mostramos todo el país."
                alcance = "pais"
            mercados, minimo = None, 3
        r = d.calcular(self.repo.precios_recientes(mercados), minimo)
        return {**r, "alcance": alcance, "descripcion": d.describir_alcance(alcance, ciudad, nombre_central),
                "ciudad": ciudad, "centrales_ciudad": disponibles, "aviso": aviso,
                "minimo_centrales": minimo}

    def mis_productos(self, usuario_id: str, semanas: int = 12, ciudad: Optional[str] = None,
                      mercado: Optional[str] = None) -> Dict[str, Any]:
        if not 4 <= semanas <= 104:
            raise DatosInvalidos("Las semanas de historia deben estar entre 4 y 104.")
        base = self.pronosticos.pronosticos(usuario_id, 1, None, False, ciudad, mercado, "lightgbm_semanal_central")
        central = next((m["mercado"] for m in base["mercados_disponibles"] if m["nombre"] == base["mercado"]), None)
        mios = self._mis_productos_sipsa(base, solo_mios=False, central=central)
        con_nombre = [p for _, p, _ in mios if p]
        pron = self.repo.pronosticos(central, con_nombre) if central else pd.DataFrame()
        desde = date.today() - timedelta(weeks=semanas + 1)
        nombre_central = base["mercado"] or "esta central"

        tarjetas = []
        for nombre, p, x in mios:
            if not p:
                tarjetas.append({"producto": nombre, "tiene_datos": False,
                                 "mensaje": x.get("mensaje") or "No encontramos este producto en los boletines del DANE."})
                continue
            serie, alcance, referencia = self._serie_con_respaldo(central, base["ciudad"], p, desde, 1)
            if serie.empty:
                tarjetas.append({"producto": nombre, "producto_sipsa": p, "tiene_datos": False,
                                 "mensaje": f"Ninguna central reportó este producto en las últimas {semanas} semanas."})
                continue
            historia = [{"semana": r.semana_inicio, "precio": _r(r.precio, 0), "minimo": _r(r.minimo, 0), "maximo": _r(r.maximo, 0)}
                        for r in serie.itertuples()]
            if alcance == "central":
                futuro = self._futuro(pron, p)
            elif alcance in ("cercana", "otra_central"):
                futuro = self._futuro(self.repo.pronosticos(referencia["mercado"], [p]), p)
            else:
                futuro = []
            if alcance == "cercana":
                mensaje = (f"{base['ciudad']} no reporta este producto: se muestra {referencia['nombre']}, la central más "
                           f"cercana que sí lo reporta (a unos {referencia['distancia_km']} km).")
            elif alcance == "otra_central":
                mensaje = (f"{nombre_central} no reporta este producto: se muestra {referencia['nombre']}, "
                           f"otra central de {base['ciudad']} que sí lo reporta.")
            elif alcance == "ciudad":
                mensaje = f"{nombre_central} no reporta este producto: se muestra el promedio de las centrales de {base['ciudad']}, sin pronóstico."
            elif not futuro:
                mensaje = f"Hay precios en {nombre_central}, pero todavía no hay pronóstico para este producto aquí."
            else:
                mensaje = x.get("mensaje")
            precios = [h["precio"] for h in historia if h["precio"]]
            tarjetas.append({
                "producto": nombre, "producto_sipsa": p, "tiene_datos": True, "alcance": alcance, "referencia": referencia,
                "precio_actual": precios[-1] if precios else None,
                "cambio_4_semanas_pct": _r((precios[-1] / precios[-5] - 1) * 100) if len(precios) >= 5 else None,
                "minimo_periodo": min(precios) if precios else None, "maximo_periodo": max(precios) if precios else None,
                "historia": historia, "pronostico": futuro,
                "direccion": (futuro[0]["direccion"] if alcance in ("cercana", "otra_central") else x.get("direccion")) if futuro else None,
                "alerta": (any(f["alerta"] for f in futuro) if alcance in ("cercana", "otra_central")
                           else bool(x.get("alerta"))) if futuro else False,
                "mensaje": mensaje,
            })
        tarjetas.sort(key=lambda t: (not t.get("alerta", False), not t["tiene_datos"], t["producto"]))

        cobertura = self.repo.cobertura([m["mercado"] for m in base["mercados_disponibles"]], con_nombre,
                                        date.today() - timedelta(weeks=8))
        mercados = [{**m, "mis_productos": cobertura.get(m["mercado"], 0)} for m in base["mercados_disponibles"]]
        return {"ciudad": base["ciudad"], "mercado": base["mercado"], "mercados_disponibles": mercados,
                "total_mis_productos": len(con_nombre),
                "datos_hasta": base["datos_hasta"], "version_modelo": base["version_modelo"], "productos": tarjetas,
                "aviso": base["aviso"]}

def _estacionalidad(serie: pd.DataFrame) -> Dict[str, Any]:
    """Índice estacional mensual de una serie semanal, y qué tan repetible es cada mes."""
    if len(serie) < 104:
        return {"indice_pct": [None] * 12, "repetibilidad_pct": [None] * 12, "mes_mas_caro": None,
                "mes_mas_barato": None, "anios": 0, "mensaje": "Menos de dos años de historia: no se puede estimar el patrón."}
    s = serie.copy()
    s["semana_inicio"] = pd.to_datetime(s.semana_inicio)
    s = s.set_index("semana_inicio").precio.resample("W-SAT").mean().interpolate(limit=3)
    lp = np.log(s)
    tendencia = lp.rolling(53, center=True, min_periods=40).mean()
    desvio = (lp - tendencia).dropna()
    if desvio.empty:
        return {"indice_pct": [None] * 12, "repetibilidad_pct": [None] * 12, "mes_mas_caro": None, "mes_mas_barato": None,
                "anios": 0, "mensaje": "Historia insuficiente."}
    tabla = desvio.groupby([desvio.index.year, desvio.index.month]).mean().unstack()
    indice = tabla.mean()
    signo = np.sign(indice)
    repetible = (np.sign(tabla) == signo).sum() / tabla.notna().sum()
    indice_pct = [(_r((math.exp(indice.get(m)) - 1) * 100) if m in indice.index and not np.isnan(indice.get(m)) else None)
                  for m in range(1, 13)]
    rep = [(_r(repetible.get(m) * 100, 0) if m in repetible.index and not np.isnan(repetible.get(m)) else None) for m in range(1, 13)]
    validos = [(v, i) for i, v in enumerate(indice_pct) if v is not None]
    return {"indice_pct": indice_pct, "repetibilidad_pct": rep,
            "mes_mas_caro": MESES[max(validos)[1]] if validos else None,
            "mes_mas_barato": MESES[min(validos)[1]] if validos else None,
            "amplitud_pct": _r(max(v for v, _ in validos) - min(v for v, _ in validos)) if validos else None,
            "anios": int(tabla.notna().any(axis=1).sum()), "mensaje": None}
