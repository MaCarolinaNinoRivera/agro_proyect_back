import threading
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from src.application.errors import Conflicto, DatosInvalidos, RecursoNoEncontrado
from src.core.logger import logger
import os
import unicodedata

from src.ml.comun import MINIMO_ACIERTO_ALERTAS, TIPO_POR_DEFECTO, TIPOS, UMBRALES_ALERTA
from src.ml.metricas import (auc_movimientos, curva_umbrales, matriz_confusion, pinball,
                             resumen_regresion)
from src.ml.variables import clave_ciudad

HORIZONTES = (1, 2, 4)
HORIZONTE_PRINCIPAL = 2
_TEXTO_HORIZONTE = {1: "la próxima semana", 2: "las próximas dos semanas", 4: "el próximo mes"}

def _clave(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).lower().split())

def _redondear_pesos(valor: float) -> int:
    return int(round(valor / 50.0) * 50)

def _rango_en_palabras(precio_min: Optional[int], precio_max: Optional[int],
                       inferior: Optional[float], superior: Optional[float]) -> str:
    """Con pesos, no con direcciones: así nunca contradice al mensaje principal."""
    if precio_min is None or precio_max is None:
        return ""
    texto = f"Lo más probable es que el precio esté entre ${precio_min:,} y ${precio_max:,} por kilo.".replace(",", ".")
    if superior - inferior >= 40:
        texto += " Es un rango amplio: este precio suele moverse mucho."
    return texto

def _mensaje(nombre: str, p: dict) -> str:
    h = _TEXTO_HORIZONTE.get(p["horizonte"], f"las próximas {p['horizonte']} semanas")
    cambio = abs(p["cambio_esperado_pct"])
    if p["alerta"] and p["direccion"] == "BAJA":
        return (f"Es probable que el precio de {nombre} baje en {h} (cerca de un {cambio:.0f} %). "
                "Si tienes producto listo, conviene venderlo pronto.")
    if p["alerta"] and p["direccion"] == "SUBE":
        return (f"Es probable que el precio de {nombre} suba en {h} (cerca de un {cambio:.0f} %). "
                "Si tu producto aguanta, podrías esperar unos días para vender.")
    if p["direccion"] in ("SUBE", "BAJA"):
        movimiento = "subida" if p["direccion"] == "SUBE" else "bajada"
        return (f"El modelo ve una posible {movimiento} del precio de {nombre} en {h}, pero todavía no ha "
                "demostrado acertar con este producto en tu ciudad. Tómalo con cautela.")
    return f"El modelo no anticipa un cambio grande en el precio de {nombre} para {h}."

MINIMO_ALERTAS_CONFIABLE = 5

def _aciertos(p: dict) -> Optional[dict]:
    n, acierto = p.get("n_alertas"), p.get("acierto_alertas")
    if not n or acierto is None:
        return None
    n, aciertos = int(n), int(round(n * acierto / 100))
    if n == 1:
        texto = f"Su única alerta reciente {'acertó' if aciertos else 'no acertó'}."
    else:
        texto = f"De sus últimas {n} alertas, acertó {aciertos}."
    pocas = n < MINIMO_ALERTAS_CONFIABLE
    if pocas:
        texto += " Son pocas todavía para saber qué tan confiable es."
    return {"aciertos": aciertos, "alertas": n, "pocas_alertas": pocas, "texto": texto}

class PronosticosUseCases:
    def __init__(self, repositorio, buscar_producto: Callable[[list, str], tuple], tipo_app: Optional[str] = None):
        """
        buscar_producto(nombres_sipsa, nombre_usuario) → (nombre_sipsa | None, variantes, sinonimo)
        Es la misma búsqueda del adaptador de SIPSA ("cebolla larga" → "cebolla junca").
        tipo_app: el modelo que ven los campesinos (variable ML_TIPO_APP; por defecto, el actual por ciudad).
        """
        self.repo = repositorio
        self._buscar = buscar_producto
        self.tipo_app = tipo_app or os.getenv("ML_TIPO_APP", TIPO_POR_DEFECTO)

    def pronosticos(self, usuario_id: str, horizonte: int = HORIZONTE_PRINCIPAL, producto: Optional[str] = None,
                    todos: bool = False, ciudad: Optional[str] = None, mercado: Optional[str] = None,
                    tipo: Optional[str] = None) -> Dict[str, Any]:
        if horizonte not in HORIZONTES:
            raise DatosInvalidos(f"El horizonte debe ser 1, 2 o 4 semanas.")
        tipo = tipo or self.tipo_app
        if tipo not in TIPOS:
            raise DatosInvalidos(f"Modelo desconocido. Opciones: {', '.join(TIPOS)}.")
        ciudad = ciudad or self.repo.ciudad_de_usuario(usuario_id)
        if not ciudad:
            raise DatosInvalidos("Tu perfil no tiene ciudad. Configúrala para ver los pronósticos de tu mercado.")

        vigentes = [p for p in self.repo.pronosticos_vigentes(tipo) if clave_ciudad(p["ciudad"]) == clave_ciudad(ciudad)]
        if vigentes:
            ciudad = vigentes[0]["ciudad"]

        mercados_disponibles, mercado_elegido = [], None
        if any(p["mercado"] for p in vigentes):
            productos_por_mercado: Dict[str, set] = {}
            nombres = {}
            for p in vigentes:
                productos_por_mercado.setdefault(p["mercado"], set()).add(p["producto"])
                nombres[p["mercado"]] = p.get("mercado_nombre") or p["mercado"]
            mercados_disponibles = sorted(
                ({"mercado": m, "nombre": nombres[m], "productos": len(ps)} for m, ps in productos_por_mercado.items()),
                key=lambda x: -x["productos"])
            if mercado:
                pedido = _clave(mercado)
                mercado_elegido = next((m["mercado"] for m in mercados_disponibles
                                        if pedido == m["mercado"] or pedido in _clave(m["nombre"])), None)
                if not mercado_elegido:
                    raise DatosInvalidos(f"No hay pronósticos para la central '{mercado}' en {ciudad.rstrip('.')}. "
                                         f"Opciones: {', '.join(m['nombre'] for m in mercados_disponibles)}.")
            else:
                mercado_elegido = mercados_disponibles[0]["mercado"]
            vigentes = [p for p in vigentes if p["mercado"] == mercado_elegido]
        por_producto: Dict[str, Dict[int, dict]] = {}
        for p in vigentes:
            por_producto.setdefault(p["producto"], {})[p["horizonte"]] = p
        disponibles = sorted(por_producto)

        pedidos = [{"id": None, "nombre": producto}] if producto else self.repo.productos_de_usuario(usuario_id)
        resultado, usados = [], set()
        for pedido in pedidos:
            sipsa, _, sinonimo = self._buscar(disponibles, pedido["nombre"]) if disponibles else (None, [], None)
            if not sipsa:
                resultado.append({
                    "producto": pedido["nombre"], "producto_id": pedido["id"], "producto_sipsa": None,
                    "tiene_pronostico": False, "es_mio": not producto,
                    "mensaje": (f"No hay pronóstico para {pedido['nombre']} en {ciudad}: no está entre los "
                                f"{len(disponibles)} productos con precio diario del DANE en tu ciudad."
                                if disponibles else
                                f"No hay pronóstico para {pedido['nombre']} en {ciudad}."),
                })
                continue
            usados.add(sipsa)
            resultado.append(self._armar(pedido["nombre"], pedido["id"], sipsa, por_producto[sipsa], horizonte,
                                         es_mio=not producto, equivalencia=sinonimo))
        if todos and not producto:
            for sipsa in disponibles:
                if sipsa not in usados:
                    resultado.append(self._armar(sipsa.capitalize(), None, sipsa, por_producto[sipsa], horizonte, es_mio=False))

        resultado.sort(key=lambda r: (not r.get("es_mio"), not r.get("alerta", False), not r.get("tiene_pronostico"), r["producto"]))
        base = max((p["semana_base"] for p in vigentes), default=None)
        return {
            "ciudad": ciudad,
            "modelo": tipo,
            "mercado": next((m["nombre"] for m in mercados_disponibles if m["mercado"] == mercado_elegido), None),
            "mercados_disponibles": mercados_disponibles,
            "horizonte": horizonte,
            "horizonte_texto": _TEXTO_HORIZONTE[horizonte],
            "datos_hasta": (base + timedelta(days=6)).isoformat() if base else None,
            "version_modelo": vigentes[0]["version_modelo"] if vigentes else None,
            "resumen": {
                "con_alerta": sum(1 for r in resultado if r.get("alerta")),
                "con_pronostico": sum(1 for r in resultado if r.get("tiene_pronostico")),
                "sin_pronostico": sum(1 for r in resultado if not r.get("tiene_pronostico")),
            },
            "aviso": "Son pronósticos del precio mayorista en la central de tu ciudad, no del precio en finca. "
                     "Indican una tendencia probable, no una certeza.",
            "ciudad_con_cobertura": bool(vigentes),
            "mensaje_ciudad": None if vigentes else (
                f"Todavía no hay pronósticos para {ciudad}: el DANE no publica precios mayoristas diarios de esta "
                "ciudad. Puedes consultar los de otra ciudad cercana."),
            "productos": resultado,
        }

    def _armar(self, nombre: str, producto_id, sipsa: str, horizontes: Dict[int, dict], h: int,
               es_mio: bool, equivalencia: Optional[str] = None) -> dict:
        p = horizontes.get(h)
        if not p:
            return {"producto": nombre, "producto_id": producto_id, "producto_sipsa": sipsa, "tiene_pronostico": False,
                    "es_mio": es_mio, "mensaje": f"No hay pronóstico a {h} semanas para {nombre} esta semana."}
        inferior, superior = p["rango_inferior_pct"], p["rango_superior_pct"]
        precio_min = _redondear_pesos(p["precio_base"] * (1 + inferior / 100)) if inferior is not None else None
        precio_max = _redondear_pesos(p["precio_base"] * (1 + superior / 100)) if superior is not None else None
        return {
            "producto": nombre, "producto_id": producto_id, "producto_sipsa": sipsa, "es_mio": es_mio,
            "equivalencia": f"Se usa el precio de '{sipsa}' de SIPSA." if equivalencia else None,
            "tiene_pronostico": True,
            "precio_actual": round(p["precio_base"], 0),
            "unidad": "COP/kg",
            "direccion": p["direccion"],
            "alerta": bool(p["alerta"]),
            "confiable": bool(p["confiable"]),
            "cambio_esperado_pct": round(p["cambio_esperado_pct"], 1),
            "rango": {
                "inferior_pct": round(inferior, 1) if inferior is not None else None,
                "superior_pct": round(superior, 1) if superior is not None else None,
                "inferior_precio": precio_min,
                "superior_precio": precio_max,
                "texto": _rango_en_palabras(precio_min, precio_max, inferior, superior),
            },
            "mensaje": _mensaje(nombre, p),
            "historial_aciertos": _aciertos(p),
            "motivo_confiabilidad": None if p["confiable"] else p.get("motivo_confiabilidad"),
            "otros_horizontes": [
                {"horizonte": oh, "texto": _TEXTO_HORIZONTE[oh], "direccion": op["direccion"], "alerta": bool(op["alerta"]),
                 "cambio_esperado_pct": round(op["cambio_esperado_pct"], 1)}
                for oh, op in sorted(horizontes.items()) if oh != h
            ],
        }

TAREAS = ("ENTRENAMIENTO", "PREDICCION", "EVALUACION")
_locks = {(t, m): threading.Lock() for t in TAREAS for m in TIPOS}

def _validar_tipo(tipo_modelo: Optional[str]) -> str:
    tipo_modelo = tipo_modelo or TIPO_POR_DEFECTO
    if tipo_modelo not in TIPOS:
        raise DatosInvalidos(f"Tipo de modelo desconocido. Opciones: {', '.join(TIPOS)}.")
    return tipo_modelo

class AdministracionModeloUseCases:
    def __init__(self, repositorio, entrenar: Callable, predecir: Callable, evaluar: Callable):
        self.repo = repositorio
        self._acciones = {"ENTRENAMIENTO": entrenar, "PREDICCION": predecir, "EVALUACION": evaluar}

    def ejecutar(self, tarea_nombre: str, en_segundo_plano: bool, tipo_modelo: Optional[str] = None) -> Dict[str, Any]:
        """Ejecuta una tarea a mano para un tipo de modelo. El entrenamiento corre en segundo plano."""
        tipo_modelo = _validar_tipo(tipo_modelo)
        lock = _locks[(tarea_nombre, tipo_modelo)]
        ocupado = f"Ya hay una tarea de {tarea_nombre.lower()} del modelo {tipo_modelo} en curso. Espera a que termine."
        if not lock.acquire(blocking=False):
            raise Conflicto(ocupado)
        if self.repo.ejecucion_en_curso(tarea_nombre, tipo_modelo):
            lock.release()
            raise Conflicto(ocupado)

        def tarea():
            try:
                return self._acciones[tarea_nombre](origen="MANUAL", tipo=tipo_modelo)
            except Exception as exc:
                logger.warning("%s manual (%s) falló: %s", tarea_nombre, tipo_modelo, exc)
                raise
            finally:
                lock.release()

        if en_segundo_plano:
            threading.Thread(target=lambda: _silencioso(tarea), name=f"ml-{tarea_nombre.lower()}", daemon=True).start()
            return {"estado": "EN_CURSO", "mensaje": "Iniciado. Consulta su resultado en las ejecuciones."}
        return tarea()

    def modelos(self, limite: int = 20) -> List[dict]:
        return self.repo.modelos(limite)

    def metricas(self, modelo_id: int, por_producto: bool) -> List[dict]:
        filas = self.repo.metricas_modelo(modelo_id, por_producto)
        if not filas:
            raise RecursoNoEncontrado("El modelo no existe o no tiene métricas.")
        return filas

    def monitoreo(self, horizonte: int, semanas: int, ciudad: str, producto: str, mercado: str = "",
                  tipo_modelo: Optional[str] = None) -> List[dict]:
        if horizonte not in HORIZONTES or not 1 <= semanas <= 104:
            raise DatosInvalidos("Horizonte 1, 2 o 4; entre 1 y 104 semanas.")
        filas = self.repo.monitoreo(_validar_tipo(tipo_modelo), horizonte, semanas, ciudad, mercado, producto)
        for f in filas:
            regla, modelo = f["error_regla_pct"], f["error_modelo_pct"]
            f["mejora_pct"] = round((1 - modelo / regla) * 100, 1) if regla else None
            f["precision_alertas"] = round(f["aciertos_alertas"] / f["n_alertas"], 4) if f.get("n_alertas") else None
            f["sensibilidad"] = round(f["mov_anunciados"] / f["n_mov_grandes"], 4) if f.get("n_mov_grandes") else None
            f["cobertura_rango"] = round(f["en_rango"] / f["n_rango"], 4) if f.get("n_rango") else None
        return filas

    def confiabilidad(self, horizonte: int, tipo_modelo: Optional[str] = None) -> List[dict]:
        return self.repo.confiabilidad(_validar_tipo(tipo_modelo), horizonte)

    def alarmas(self, solo_pendientes: bool, limite: int = 50) -> List[dict]:
        return self.repo.alarmas(solo_pendientes, limite)

    def atender_alarma(self, alarma_id: int, usuario_id: str, nota: Optional[str]) -> Dict[str, Any]:
        if not self.repo.atender_alarma(alarma_id, usuario_id, (nota or "").strip()[:500] or None):
            raise RecursoNoEncontrado("La alarma no existe o ya fue atendida.")
        return {"mensaje": "Alarma marcada como atendida."}

    def ejecuciones(self, tarea: Optional[str], limite: int = 30, tipo_modelo: Optional[str] = None) -> List[dict]:
        if tarea and tarea not in TAREAS:
            raise DatosInvalidos("Tarea: ENTRENAMIENTO, PREDICCION o EVALUACION.")
        if tipo_modelo:
            _validar_tipo(tipo_modelo)
        return self.repo.ejecuciones(tarea, tipo_modelo, limite)

def _silencioso(tarea):
    try:
        tarea()
    except Exception:
        pass

FUENTES = ("prueba", "produccion")
MINIMO_PARA_CURVA = 100

class MetricasModeloUseCases:
    """
    Métricas para el tablero del administrador. Dos fuentes:
      · "prueba":     lo que midió el entrenamiento del campeón en semanas que el modelo no vio.
      · "produccion": los pronósticos reales, ya comparados con el precio que ocurrió.
    """

    def __init__(self, repositorio):
        self.repo = repositorio

    def _campeon(self, tipo: str) -> dict:
        c = self.repo.campeon(tipo)
        if not c:
            raise RecursoNoEncontrado(f"No hay modelo campeón del tipo {tipo}. Entrena uno primero.")
        return c

    @staticmethod
    def _validar(horizonte: Optional[int] = None, semanas: Optional[int] = None, fuente: Optional[str] = None):
        if horizonte is not None and horizonte not in HORIZONTES:
            raise DatosInvalidos("El horizonte debe ser 1, 2 o 4 semanas.")
        if semanas is not None and not 1 <= semanas <= 104:
            raise DatosInvalidos("Las semanas deben estar entre 1 y 104.")
        if fuente is not None and fuente not in FUENTES:
            raise DatosInvalidos("La fuente debe ser 'prueba' o 'produccion'.")

    def resumen(self, tipo_modelo: Optional[str]) -> Dict[str, Any]:
        tipo = _validar_tipo(tipo_modelo)
        campeon = self.repo.campeon(tipo)
        prueba = {}
        for h in HORIZONTES:
            m = ((campeon or {}).get("metricas") or {}).get(f"h{h}") or {}
            mz = (m.get("clasificacion") or {}).get("matriz") or {}
            prueba[str(h)] = {
                "mejora_pct": m.get("mejora_pct"), "acierto_alertas": m.get("acierto_alertas"),
                "n_alertas": m.get("n_alertas"), "cobertura_rango": m.get("cobertura_rango"), "escala": m.get("escala"),
                "sensibilidad_sube": ((mz.get("por_clase") or {}).get("SUBE") or {}).get("sensibilidad"),
                "sensibilidad_baja": ((mz.get("por_clase") or {}).get("BAJA") or {}).get("sensibilidad"),
                "auc": (m.get("clasificacion") or {}).get("auc"),
            }
        return {
            "tipo": tipo,
            "es_el_de_la_app": tipo == os.getenv("ML_TIPO_APP", TIPO_POR_DEFECTO),
            "campeon": None if not campeon else {
                "id": campeon["id"], "version": campeon["version"], "promovido_en": campeon["promovido_en"],
                "entrenado_hasta": campeon["entrenamiento_hasta"], "series": campeon["n_series"], "filas": campeon["n_filas"],
                "tamano_bytes": campeon["artefacto_bytes"], "umbrales_alerta": campeon["umbrales_alerta"],
            },
            "metricas_prueba": prueba,
            **self.repo.estado_operativo(tipo),
        }

    def metricas_produccion(self, tipo_modelo: Optional[str], semanas: int = 12) -> Dict[str, Any]:
        tipo = _validar_tipo(tipo_modelo)
        self._validar(semanas=semanas)
        horizontes = {}
        for h in HORIZONTES:
            d = self.repo.evaluados(tipo, h, semanas)
            if not d:
                horizontes[str(h)] = None
                continue
            real = [x["cambio_real_pct"] for x in d]
            anunciada = [x["direccion"] for x in d]
            mostrada = [x["direccion"] if x["alerta"] else "ESTABLE" for x in d]
            con_crudo = [x for x in d if x["cambio_crudo_pct"] is not None]
            con_rango = [x for x in d if x["rango_inferior_pct"] is not None and x["rango_superior_pct"] is not None]
            todas = matriz_confusion(anunciada, real, h)
            vistas = matriz_confusion(mostrada, real, h)
            horizontes[str(h)] = {
                "pronosticos": len(d),
                "semanas": {"desde": min(x["semana_objetivo"] for x in d), "hasta": max(x["semana_objetivo"] for x in d)},
                "error": resumen_regresion([x["error_abs_pct"] for x in d], real),
                "modelo": {"exactitud": todas["exactitud"], "f1_promedio": todas["f1_promedio"],
                           "por_clase": todas["por_clase"], "errores_graves": todas["errores_graves"],
                           "falsas_alarmas": todas["falsas_alarmas"], "no_anunciados": todas["no_anunciados"]},
                "alertas_mostradas": {"alertas": vistas["alertas"], "acierto_direccion": vistas["acierto_direccion_alertas"],
                                      "por_clase": vistas["por_clase"]},
                "auc": auc_movimientos([x["cambio_crudo_pct"] for x in con_crudo], [x["cambio_real_pct"] for x in con_crudo], h)
                       if len(con_crudo) >= MINIMO_PARA_CURVA else None,
                "rango": {
                    "cobertura": round(sum(x["rango_inferior_pct"] <= x["cambio_real_pct"] <= x["rango_superior_pct"]
                                           for x in con_rango) / len(con_rango), 4) if con_rango else None,
                    "cobertura_esperada": 0.8,
                    "pinball_pct": pinball([x["cambio_real_pct"] for x in con_rango], [x["rango_inferior_pct"] for x in con_rango],
                                           [x["rango_superior_pct"] for x in con_rango]) if con_rango else None,
                },
            }
        return {"tipo": tipo, "semanas": semanas, "horizontes": horizontes}

    def matriz(self, tipo_modelo: Optional[str], horizonte: int, fuente: str = "produccion", semanas: int = 12,
               solo_mostradas: bool = False, ciudad: str = "", mercado: str = "", producto: str = "") -> Dict[str, Any]:
        tipo = _validar_tipo(tipo_modelo)
        self._validar(horizonte, semanas, fuente)
        if fuente == "prueba":
            if solo_mostradas or ciudad or mercado or producto:
                raise DatosInvalidos("Con la fuente 'prueba' solo está la matriz global (sin filtros).")
            c = self._campeon(tipo)
            mz = (((c["metricas"] or {}).get(f"h{horizonte}") or {}).get("clasificacion") or {}).get("matriz")
            if not mz:
                raise RecursoNoEncontrado("El campeón se entrenó antes de esta métrica. Reentrénalo para tenerla.")
            return {"tipo": tipo, "fuente": fuente, "horizonte": horizonte, "version": c["version"], **mz}
        d = self.repo.evaluados(tipo, horizonte, semanas, ciudad, mercado, producto)
        if not d:
            raise RecursoNoEncontrado("Todavía no hay pronósticos evaluados con esos filtros.")
        anunciada = [x["direccion"] if (x["alerta"] or not solo_mostradas) else "ESTABLE" for x in d]
        mz = matriz_confusion(anunciada, [x["cambio_real_pct"] for x in d], horizonte)
        return {"tipo": tipo, "fuente": fuente, "horizonte": horizonte, "solo_mostradas": solo_mostradas,
                "filtros": {"ciudad": ciudad, "mercado": mercado, "producto": producto},
                "semanas": {"desde": min(x["semana_objetivo"] for x in d), "hasta": max(x["semana_objetivo"] for x in d)},
                **mz}

    def curva(self, tipo_modelo: Optional[str], horizonte: int, fuente: str = "prueba", semanas: int = 26) -> Dict[str, Any]:
        tipo = _validar_tipo(tipo_modelo)
        self._validar(horizonte, semanas, fuente)
        actual = round(UMBRALES_ALERTA[horizonte] * 100, 1)
        if fuente == "prueba":
            c = self._campeon(tipo)
            cl = ((c["metricas"] or {}).get(f"h{horizonte}") or {}).get("clasificacion") or {}
            if not cl.get("curva"):
                raise RecursoNoEncontrado("El campeón se entrenó antes de esta métrica. Reentrénalo para tenerla.")
            puntos, auc, origen = cl["curva"], cl.get("auc"), {"version": c["version"]}
        else:
            d = [x for x in self.repo.evaluados(tipo, horizonte, semanas) if x["cambio_crudo_pct"] is not None]
            if len(d) < MINIMO_PARA_CURVA:
                raise RecursoNoEncontrado(f"Hay {len(d)} pronósticos evaluados con el cambio crudo; se necesitan al menos "
                                          f"{MINIMO_PARA_CURVA}. Se acumulan con cada predicción diaria.")
            crudo, real = [x["cambio_crudo_pct"] for x in d], [x["cambio_real_pct"] for x in d]
            puntos, auc = curva_umbrales(crudo, real, horizonte), auc_movimientos(crudo, real, horizonte)
            origen = {"pronosticos": len(d)}
        mejor_f1 = max((p for p in puntos if p.get("f1")), key=lambda p: p["f1"], default=None)
        minima = MINIMO_ACIERTO_ALERTAS / 100
        aceptables = [p for p in puntos if p.get("precision") is not None and p["precision"] >= minima and p["alertas"] >= 20]
        recomendado = max(aceptables, key=lambda p: (p["sensibilidad"] or 0, -p["umbral_pct"]), default=None)
        return {"tipo": tipo, "fuente": fuente, "horizonte": horizonte, "umbral_actual_pct": actual,
                "umbral_recomendado_pct": recomendado["umbral_pct"] if recomendado else None,
                "criterio_recomendado": f"Avisar la mayor cantidad de movimientos con al menos {MINIMO_ACIERTO_ALERTAS:.0f} % de precisión",
                "umbral_con_mejor_f1_pct": mejor_f1["umbral_pct"] if mejor_f1 else None,
                "auc": auc, "puntos": puntos, **origen,
                "como_leerla": "Bajar el umbral avisa más movimientos (más sensibilidad) pero se equivoca más (menos precisión)."}
