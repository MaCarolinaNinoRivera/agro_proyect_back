from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence

import requests

logger = logging.getLogger(__name__)

URL = "https://www.datos.gov.co"
DATASETS = {
    "lluvia": os.environ.get("IDEAM_DATASET_LLUVIA", "s54a-sgyg"),
    "temperatura": os.environ.get("IDEAM_DATASET_TEMPERATURA", "sbwg-7ju4"),
}
TAMANO_PAGINA = 50000
ESTACIONES_POR_CONSULTA = 15
DIAS_POR_VENTANA = 31
REINTENTOS = 4
HORA_DE_LOS_DATOS = os.environ.get("IDEAM_HORA", "local").lower()
COLOMBIA_UTC = timedelta(hours=-5)

class ErrorIdeam(Exception):
    pass

def ventanas(desde_utc: datetime, hasta_utc: datetime, dias: int = DIAS_POR_VENTANA):
    """Parte [desde, hasta) en tramos de `dias` días."""
    inicio = desde_utc
    while inicio < hasta_utc:
        fin = min(inicio + timedelta(days=dias), hasta_utc)
        yield inicio, fin
        inicio = fin

def _filtro_departamentos(departamentos: Sequence[str]) -> str:
    return "(" + " OR ".join(f"upper(departamento) like '%{d.upper()}%'" for d in departamentos) + ")"

def _filtro_fechas(desde_utc: datetime, hasta_utc: datetime) -> str:
    return (f"fechaobservacion >= '{a_texto_fuente(desde_utc)}' "
            f"AND fechaobservacion < '{a_texto_fuente(hasta_utc)}'")

def a_utc(hora_texto: str) -> datetime:
    """'2026-11-08T05:00:00.000' (hora flotante de Socrata) → datetime en UTC."""
    hora = datetime.fromisoformat(hora_texto.replace("Z", "")[:19])
    if HORA_DE_LOS_DATOS == "utc":
        return hora.replace(tzinfo=timezone.utc)
    return (hora - COLOMBIA_UTC).replace(tzinfo=timezone.utc)

def a_texto_fuente(instante_utc: datetime) -> str:
    """Al revés: un instante UTC en el formato y la hora en que filtra el dataset."""
    if HORA_DE_LOS_DATOS != "utc":
        instante_utc = instante_utc + COLOMBIA_UTC
    return instante_utc.strftime("%Y-%m-%dT%H:%M:%S")

def _numero(valor: Any) -> Optional[float]:
    if valor is None or valor == "":
        return None
    try:
        return float(str(valor).replace(",", "."))
    except ValueError:
        return None

class IdeamSocrataAdapter:
    fuente = "IDEAM"

    def __init__(self, token: Optional[str] = None, sesion: Optional[requests.Session] = None):
        self.sesion = sesion or requests.Session()
        token = token or os.environ.get("SOCRATA_APP_TOKEN")
        if token:
            self.sesion.headers["X-App-Token"] = token

    def _get(self, ruta: str, params: Optional[Dict[str, Any]] = None) -> Any:
        ultimo: object = None
        for intento in range(1, REINTENTOS + 1):
            try:
                r = self.sesion.get(f"{URL}{ruta}", params=params, timeout=180)
            except requests.RequestException as exc:
                ultimo = exc
                time.sleep(5 * intento)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                ultimo = f"HTTP {r.status_code}"
                time.sleep(5 * intento)
                continue
            if r.status_code >= 400:
                raise ErrorIdeam(f"HTTP {r.status_code}: {r.text[:300]}")
            return r.json()
        raise ErrorIdeam(f"datos.gov.co no respondió tras {REINTENTOS} intentos: {ultimo}")

    def consultar(self, variable: str, params: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        """Todas las filas de una consulta SoQL, página por página. Exige $order para paginar bien."""
        if "$order" not in params:
            raise ValueError("Para paginar sin perder filas, la consulta necesita $order.")
        offset = 0
        while True:
            pagina = self._get(f"/resource/{DATASETS[variable]}.json",
                               {**params, "$limit": TAMANO_PAGINA, "$offset": offset})
            yield from pagina
            if len(pagina) < TAMANO_PAGINA:
                return
            offset += TAMANO_PAGINA

    def metadatos(self, variable: str) -> Dict[str, Any]:
        datos = self._get(f"/api/views/{DATASETS[variable]}.json")
        return {
            "nombre": datos.get("name"),
            "licencia": (datos.get("license") or {}).get("name"),
            "columnas": {c.get("fieldName"): c.get("dataTypeName") for c in datos.get("columns", [])},
        }

    def estaciones(self, variable: str, departamentos: Sequence[str], desde_utc: datetime,
                   hasta_utc: datetime) -> List[Dict[str, Any]]:
        """Estaciones con datos en el periodo, consultando mes por mes."""
        mejores: Dict[str, Dict[str, Any]] = {}
        for inicio, fin in ventanas(desde_utc, hasta_utc):
            logger.info("Estaciones de %s: %s a %s", variable, inicio.date(), fin.date())
            filas = self.consultar(variable, {
                "$select": "codigoestacion, nombreestacion, departamento, municipio, latitud, longitud, "
                           "count(*) AS lecturas",
                "$where": f"{_filtro_departamentos(departamentos)} AND {_filtro_fechas(inicio, fin)}",
                "$group": "codigoestacion, nombreestacion, departamento, municipio, latitud, longitud",
                "$order": "codigoestacion",
            })
            for f in filas:
                lat, lon = _numero(f.get("latitud")), _numero(f.get("longitud"))
                if lat is None or lon is None:
                    continue
                codigo = str(f["codigoestacion"]).strip()
                lecturas = int(_numero(f.get("lecturas")) or 0)
                e = mejores.get(codigo)
                if e is None:
                    e = mejores[codigo] = {
                        "codigo_estacion": codigo, "nombre": (f.get("nombreestacion") or "").strip(),
                        "departamento": f.get("departamento"), "municipio_texto": f.get("municipio"),
                        "latitud": lat, "longitud": lon, "lecturas": 0, "lecturas_ubicacion": 0,
                        "primera_obs": inicio, "ultima_obs": fin,
                    }
                e["lecturas"] += lecturas
                e["ultima_obs"] = max(e["ultima_obs"], fin)
                if lecturas > e["lecturas_ubicacion"]:
                    e.update(latitud=lat, longitud=lon, lecturas_ubicacion=lecturas,
                             nombre=(f.get("nombreestacion") or "").strip() or e["nombre"])
        return list(mejores.values())

    def horarias(self, variable: str, codigos: Sequence[str], desde_utc: datetime,
                 hasta_utc: datetime) -> Iterator[Dict[str, Any]]:
        """Una fila por estación, sensor y hora, agrupada en el servidor. Mes por mes, 15 estaciones a la vez."""
        for inicio, fin in ventanas(desde_utc, hasta_utc):
            for i in range(0, len(codigos), ESTACIONES_POR_CONSULTA):
                grupo = codigos[i:i + ESTACIONES_POR_CONSULTA]
                lista = ", ".join(f"'{c}'" for c in grupo)
                logger.info("%s: %s a %s, estaciones %s-%s de %s", variable, inicio.date(), fin.date(),
                            i + 1, i + len(grupo), len(codigos))
                filas = self.consultar(variable, {
                    "$select": "codigoestacion, codigosensor, date_trunc_ymd(fechaobservacion) AS dia, "
                               "date_extract_hh(fechaobservacion) AS h, "
                               "min(valorobservado) AS minimo, max(valorobservado) AS maximo, "
                               "avg(valorobservado) AS media, sum(valorobservado) AS suma, count(*) AS lecturas",
                    "$where": f"codigoestacion IN ({lista}) AND {_filtro_fechas(inicio, fin)}",
                    "$group": "codigoestacion, codigosensor, dia, h",
                    "$order": "codigoestacion, codigosensor, dia, h",
                })
                for f in filas:
                    yield {
                        "variable": variable,
                        "codigo_estacion": str(f["codigoestacion"]).strip(),
                        "codigo_sensor": str(f.get("codigosensor") or "").strip(),
                        "hora_utc": a_utc(f"{f['dia'][:10]}T{int(_numero(f['h'])):02d}:00:00"),
                        "minimo": _numero(f.get("minimo")),
                        "maximo": _numero(f.get("maximo")),
                        "media": _numero(f.get("media")),
                        "suma": _numero(f.get("suma")),
                        "lecturas": int(_numero(f.get("lecturas")) or 0),
                    }

    def ciclo_diario(self, variable: str, departamentos: Sequence[str], dias: int = 7) -> Dict[int, float]:
        """Promedio por hora del día (según el reloj del dataset). Sirve para saber si es hora local o UTC."""
        desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT00:00:00")
        filas = self._get(f"/resource/{DATASETS[variable]}.json", {
            "$select": "date_extract_hh(fechaobservacion) AS h, avg(valorobservado) AS media",
            "$where": f"{_filtro_departamentos(departamentos)} AND fechaobservacion >= '{desde}'",
            "$group": "h", "$order": "h", "$limit": 24,
        })
        return {int(_numero(f["h"])): _numero(f["media"]) for f in filas if f.get("media") is not None}

    def sensores(self, variable: str, departamentos: Sequence[str], dias: int = 90) -> List[Dict[str, Any]]:
        desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT00:00:00")
        return self._get(f"/resource/{DATASETS[variable]}.json", {
            "$select": "codigosensor, descripcionsensor, unidadmedida, count(*) AS lecturas",
            "$where": f"{_filtro_departamentos(departamentos)} AND fechaobservacion >= '{desde}'",
            "$group": "codigosensor, descripcionsensor, unidadmedida",
            "$order": "lecturas DESC", "$limit": 50,
        })
