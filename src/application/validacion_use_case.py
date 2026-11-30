from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Dict, List, Optional

from src.application.municipios_use_cases import distancia_km
from src.application.validacion_pronostico import (
    ALTITUD_MAXIMA_AGRICOLA_M, EVENTOS, REFERENCIAS, VARIANTES, VARIANTES_MODELO,
    a_estacion, curva_eventos, errores, mejor_umbral, predicciones,
)

SESGO_MAXIMO_CREIBLE_C = 6.0
PARES_MINIMOS_PARA_JUZGAR = 60
KM_MAXIMOS = 30
DIFERENCIA_ALTITUD_MAXIMA_M = 300
KM_POR_100_M = 2
DIAS_VALIDOS_MINIMOS = 90
CRITERIOS = {
    "anticipacion_dias": 1,
    "mae_maximo_c": 2.0,
    "debe_ganar_a": list(REFERENCIAS),
    "evento": "riesgo_3c",
    "pod_minimo": 0.75,
    "far_maximo": 0.50,
    "eventos_minimos": 30,
}

class ValidacionUseCase:
    def __init__(self, repo):
        self.repo = repo

    def asignar_estaciones(self) -> Dict[str, Any]:
        estaciones = self.repo.estaciones_candidatas(DIAS_VALIDOS_MINIMOS)
        departamentos = sorted({e["codigo_divipola"][:2] for e in estaciones if e["codigo_divipola"]})
        municipios = self.repo.municipios_de(departamentos)
        revisadas = self.repo.asignaciones_revisadas()

        filas, sin_estacion, cercana_descartada = [], [], []
        for m in municipios:
            if m["codigo_divipola"] in revisadas:
                continue
            candidatas = []
            for e in estaciones:
                km = distancia_km(m["latitud"], m["longitud"], e["latitud"], e["longitud"])
                dif = e["altitud_m"] - m["altitud_m"]
                candidatas.append((km, dif, e))
            validas = [(km + abs(dif) / 100 * KM_POR_100_M, km, dif, e) for km, dif, e in candidatas
                       if km <= KM_MAXIMOS and abs(dif) <= DIFERENCIA_ALTITUD_MAXIMA_M]
            cercana = min(candidatas, key=lambda c: c[0]) if candidatas else None

            if validas:
                puntaje, km, dif, e = min(validas, key=lambda v: v[0])
                filas.append({"codigo_divipola": m["codigo_divipola"], "codigo_estacion": e["codigo_estacion"],
                              "metodo": "automatica", "distancia_km": round(km, 1),
                              "diferencia_altitud_m": round(dif, 1), "puntaje": round(puntaje, 2), "nota": None})
                if cercana and cercana[2]["codigo_estacion"] != e["codigo_estacion"]:
                    cercana_descartada.append(
                        f"{m['municipio']}: se eligió {e['nombre']} ({km:.0f} km, {dif:+.0f} m) en vez de la más "
                        f"cercana, {cercana[2]['nombre']} ({cercana[0]:.0f} km, {cercana[1]:+.0f} m)")
            else:
                nota = None
                if cercana:
                    nota = (f"La más cercana ({cercana[2]['nombre']}) está a {cercana[0]:.0f} km y "
                            f"{cercana[1]:+.0f} m: no representa bien al municipio.")
                filas.append({"codigo_divipola": m["codigo_divipola"], "codigo_estacion": None,
                              "metodo": "sin_estacion", "distancia_km": None, "diferencia_altitud_m": None,
                              "puntaje": None, "nota": nota})
                sin_estacion.append(m["municipio"])

        self.repo.guardar_asignaciones(filas)
        return {
            "municipios": len(municipios),
            "con_estacion": sum(1 for f in filas if f["codigo_estacion"]),
            "sin_estacion": len(sin_estacion),
            "revisadas_a_mano_sin_tocar": len(revisadas),
            "elegidas_por_altitud_y_no_por_cercania": cercana_descartada[:15],
        }

    def asignar_a_mano(self, codigo_divipola: str, codigo_estacion: Optional[str],
                       usuario_id: Optional[str], nota: Optional[str]) -> None:
        self.repo.asignar_a_mano(codigo_divipola, codigo_estacion, usuario_id, nota)

    def informe(self, desde: date, hasta: date, modelo: str = "gfs") -> Dict[str, Any]:
        todos = self.repo.pares_todas_las_estaciones(modelo, desde, hasta)
        observadas = self.repo.minimas_observadas()
        info = self.repo.info_estaciones()

        dudosas = self._ubicaciones_dudosas(todos, info)
        self.repo.marcar_ubicaciones_dudosas(dudosas)
        pares = [p for p in todos if p.codigo_estacion not in dudosas]
        agricolas = [p for p in pares if p.altitud_estacion <= ALTITUD_MAXIMA_AGRICOLA_M]
        filas = predicciones(agricolas, observadas)

        resultados: Dict[str, Any] = {
            "pares_totales": len(pares),
            "pares_zona_agricola": len(agricolas),
            "pares_comparables": len(filas),
            "estaciones": len({p.codigo_estacion for p in agricolas}),
            "excluidas_por_altitud": sorted({info[p.codigo_estacion]["nombre"] for p in pares
                                             if p.altitud_estacion > ALTITUD_MAXIMA_AGRICOLA_M}),
            "excluidas_por_ubicacion_dudosa": [f"{info[c]['nombre']}: {nota}" for c, nota in dudosas.items()],
            "por_anticipacion": {},
        }
        for dias in (0, 1, 2):
            sub = [f for f in filas if f["par"].dias == dias]
            if not sub:
                continue
            bloque: Dict[str, Any] = {"n": len(sub), "errores": {v: errores(sub, v) for v in VARIANTES}, "eventos": {}}
            for nombre, umbral in EVENTOS.items():
                observados = sum(1 for f in sub if f["par"].observada <= umbral)
                curvas = {v: curva_eventos(sub, v, umbral) for v in VARIANTES_MODELO}
                bloque["eventos"][nombre] = {
                    "observados": observados,
                    "mejor": {v: mejor_umbral(curvas[v], CRITERIOS["pod_minimo"], CRITERIOS["far_maximo"])
                              for v in VARIANTES_MODELO},
                    "mejor_posible": {v: max((c for c in curvas[v] if c["csi"] is not None),
                                             key=lambda c: c["csi"], default=None) for v in VARIANTES_MODELO},
                    "curvas": curvas,
                }
            resultados["por_anticipacion"][dias] = bloque

        objetivo = [f for f in filas if f["par"].dias == CRITERIOS["anticipacion_dias"]]
        resultados["desgloses"] = self._desgloses(objetivo, info)
        veredicto, razones, elegido = self._veredicto(resultados)
        resultados["veredicto"] = {"valor": veredicto, "razones": razones, "variante_elegida": elegido}
        resumen = self._resumen(resultados, veredicto, razones, elegido, desde, hasta)

        self.repo.guardar_validacion(modelo, desde, hasta, CRITERIOS, resultados, veredicto, resumen)
        return {"veredicto": veredicto, "resumen": resumen, "resultados": resultados}

    @staticmethod
    def _ubicaciones_dudosas(pares, info) -> Dict[str, str]:
        por_estacion = defaultdict(list)
        for p in pares:
            por_estacion[p.codigo_estacion].append(a_estacion(p) - p.observada)
        dudosas = {}
        for codigo, errs in por_estacion.items():
            if len(errs) < PARES_MINIMOS_PARA_JUZGAR:
                continue
            sesgo = sum(errs) / len(errs)
            if abs(sesgo) > SESGO_MAXIMO_CREIBLE_C:
                dudosas[codigo] = (
                    f"lo medido difiere en promedio {abs(sesgo):.1f} °C de lo esperado para "
                    f"{info[codigo]['altitud_m']:.0f} m ({'más caliente' if sesgo < 0 else 'más frío'}): "
                    "revisar sus coordenadas en el IDEAM")
        return dudosas

    @staticmethod
    def _desgloses(filas: List[Dict], info: Dict[str, Dict]) -> Dict[str, Any]:
        def grupo(clave) -> Dict[str, Any]:
            grupos = defaultdict(list)
            for f in filas:
                grupos[clave(f)].append(f)
            return {g: {"gfs_altitud": errores(v, "gfs_altitud"), "gfs_altitud_sesgo": errores(v, "gfs_altitud_sesgo")}
                    for g, v in sorted(grupos.items())}

        def banda(alt: float) -> str:
            return "menos de 2.000 m" if alt < 2000 else "2.000 a 2.800 m" if alt < 2800 else "más de 2.800 m"

        por_estacion = []
        for codigo, fs in sorted(_agrupar(filas, lambda f: f["par"].codigo_estacion).items()):
            e = info[codigo]
            por_estacion.append({"codigo": codigo, "nombre": e["nombre"], "altitud_m": e["altitud_m"],
                                 "frecuencia": e["frecuencia"], **errores(fs, "gfs_altitud"),
                                 "mae_con_sesgo": errores(fs, "gfs_altitud_sesgo")["mae"]})
        return {
            "por_temporada": grupo(lambda f: "seca (dic–feb)" if f["par"].fecha.month in (12, 1, 2) else "resto del año"),
            "por_altitud": grupo(lambda f: banda(f["par"].altitud_estacion)),
            "por_frecuencia": grupo(lambda f: info[f["par"].codigo_estacion]["frecuencia"]),
            "por_estacion": sorted(por_estacion, key=lambda x: -x["mae"]),
        }

    @staticmethod
    def _veredicto(r: Dict[str, Any]):
        bloque = r["por_anticipacion"].get(CRITERIOS["anticipacion_dias"])
        if not bloque:
            return "insuficiente", ["No hay pronósticos con la anticipación evaluada."], None
        evento = bloque["eventos"][CRITERIOS["evento"]]
        if evento["observados"] < CRITERIOS["eventos_minimos"]:
            return "insuficiente", [f"Solo hay {evento['observados']} noches frías medidas; se necesitan "
                                    f"{CRITERIOS['eventos_minimos']} para concluir."], None

        e = bloque["errores"]
        elegido = min(("gfs_altitud", "gfs_altitud_sesgo"), key=lambda v: e[v]["mae"])
        razones = []
        if e[elegido]["mae"] > CRITERIOS["mae_maximo_c"]:
            razones.append(f"El error promedio de la mínima es {e[elegido]['mae']} °C; el máximo aceptado es "
                           f"{CRITERIOS['mae_maximo_c']} °C.")
        for ref in CRITERIOS["debe_ganar_a"]:
            if e[elegido]["mae"] >= e[ref]["mae"]:
                razones.append(f"No le gana a la referencia '{ref}' ({e[elegido]['mae']} °C contra {e[ref]['mae']} °C).")
        if evento["mejor"][elegido] is None:
            razones.append(f"Ningún umbral de aviso anticipa al menos el {CRITERIOS['pod_minimo']:.0%} de las noches "
                           f"frías con a lo sumo {CRITERIOS['far_maximo']:.0%} de falsas alarmas.")
        return ("pasa" if not razones else "no_pasa"), razones, elegido

    @staticmethod
    def _resumen(r, veredicto, razones, elegido, desde, hasta) -> str:
        nombres = {"gfs_altitud": "corregido por altitud", "gfs_altitud_sesgo": "corregido por altitud y por el error de cada estación"}
        lineas = [f"Periodo {desde} a {hasta}: {r['pares_comparables']:,} comparaciones en {r['estaciones']} estaciones."]
        bloque = r["por_anticipacion"].get(CRITERIOS["anticipacion_dias"])
        if bloque and elegido:
            e, ev = bloque["errores"], bloque["eventos"][CRITERIOS["evento"]]
            lineas.append(
                f"Para la noche siguiente, el pronóstico {nombres[elegido]} se equivoca en promedio {e[elegido]['mae']} °C "
                f"(sin corregir: {e['gfs_crudo']['mae']} °C; 'igual que la última noche': {e['persistencia']['mae']} °C; "
                f"promedio del mes: {e['climatologia']['mae']} °C).")
            mejor = ev["mejor"][elegido]
            if mejor:
                lineas.append(
                    f"Avisando cuando el pronóstico baje de {mejor['umbral']} °C, se anticipan {mejor['aciertos']} de "
                    f"{mejor['aciertos'] + mejor['perdidas']} noches frías (≤ 3 °C), con {mejor['falsas']} falsas alarmas.")
        lineas.append({"pasa": "VEREDICTO: PASA. Se pueden encender las alertas de helada con el umbral indicado.",
                       "no_pasa": "VEREDICTO: NO PASA. Las alertas de helada siguen apagadas.",
                       "insuficiente": "VEREDICTO: DATOS INSUFICIENTES. Las alertas de helada siguen apagadas."}[veredicto])
        lineas += [f"· {x}" for x in razones]
        return "\n".join(lineas)

def _agrupar(filas, clave):
    grupos = defaultdict(list)
    for f in filas:
        grupos[clave(f)].append(f)
    return grupos
