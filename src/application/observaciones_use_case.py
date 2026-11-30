from __future__ import annotations

import difflib
import logging
from dataclasses import asdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from src.application.calidad_observaciones import COLOMBIA_UTC, HORA_INICIO_DIA_LOCAL, diarios_de_estacion
from src.application.municipios_use_cases import distancia_km
from src.domain.geo_entities import normalizar

logger = logging.getLogger(__name__)

VARIABLES = ("temperatura", "lluvia")
DIAS_DE_REPASO = 3
PARECIDO_MINIMO = 0.8
KM_MAXIMOS_A_LA_CABECERA = 40

def municipio_de_estacion(departamento: str, municipio: str, lat: float, lon: float,
                          municipios: Dict) -> tuple:
    """
    (código, método). Métodos: exacto · nombre_completo ("GUICÁN" → "GÜICÁN DE LA SIERRA") ·
    nombre_parecido ("PISVA" → "PISBA"), comprobado por distancia · None si no hay uno confiable.
    """
    dep, mun = normalizar(departamento), normalizar(municipio)
    if (dep, mun) in municipios:
        return municipios[(dep, mun)][0], "exacto"
    del_departamento = {m: v for (d, m), v in municipios.items() if d == dep}

    def cerca(v) -> bool:
        return distancia_km(lat, lon, v[1], v[2]) <= KM_MAXIMOS_A_LA_CABECERA

    completos = [v for m, v in del_departamento.items() if m.startswith(mun + " ")]
    if len(completos) == 1 and cerca(completos[0]):
        return completos[0][0], "nombre_completo"
    parecidos = difflib.get_close_matches(mun, list(del_departamento), n=2, cutoff=PARECIDO_MINIMO)
    if len(parecidos) == 1 and cerca(del_departamento[parecidos[0]]):
        return del_departamento[parecidos[0]][0], "nombre_parecido"
    return None, None

def inicio_dia_utc(fecha: date) -> datetime:
    """01:00 hora de Colombia del día `fecha`, en UTC."""
    return datetime.combine(fecha, time(HORA_INICIO_DIA_LOCAL), tzinfo=timezone.utc) - COLOMBIA_UTC

class ObservacionesUseCase:
    def __init__(self, repo, fuente, elevacion=None):
        self.repo = repo
        self.fuente = fuente
        self.elevacion = elevacion

    def sincronizar_estaciones(self, departamentos: Sequence[str], desde: datetime, hasta: datetime) -> Dict[str, Any]:
        """Estaciones con datos en el periodo (solo esas interesan para comparar con el pronóstico)."""
        por_codigo: Dict[str, Dict[str, Any]] = {}
        for variable in VARIABLES:
            for e in self.fuente.estaciones(variable, departamentos, desde, hasta):
                actual = por_codigo.setdefault(e["codigo_estacion"], {
                    **e, "mide_temperatura": False, "mide_lluvia": False,
                })
                actual[f"mide_{variable}"] = True
                actual["primera_obs"] = min(filter(None, [actual["primera_obs"], e["primera_obs"]]), default=None)
                actual["ultima_obs"] = max(filter(None, [actual["ultima_obs"], e["ultima_obs"]]), default=None)

        municipios = self.repo.municipios_por_nombre()
        sin_municipio, aproximados = [], []
        for e in por_codigo.values():
            codigo, metodo = municipio_de_estacion(
                e["departamento"], e["municipio_texto"], e["latitud"], e["longitud"], municipios)
            e["codigo_divipola"] = codigo
            if codigo is None:
                sin_municipio.append(f"{e['codigo_estacion']} ({e['municipio_texto']})")
            elif metodo != "exacto":
                aproximados.append(f"{e['municipio_texto']} → {codigo}")

        conocidas = self.repo.altitudes_conocidas()
        pendientes = []
        for codigo, e in por_codigo.items():
            previa = conocidas.get(codigo)
            if previa and previa[2] is not None and abs(previa[0] - e["latitud"]) < 1e-5 \
                    and abs(previa[1] - e["longitud"]) < 1e-5:
                e["altitud_m"] = previa[2]
            else:
                e["altitud_m"] = None
                pendientes.append((codigo, e["latitud"], e["longitud"]))
        sin_altitud: List[str] = []
        if pendientes and self.elevacion is not None:
            altitudes, sin_altitud = self.elevacion.altitudes(pendientes)
            for codigo, alt in altitudes.items():
                por_codigo[codigo]["altitud_m"] = alt

        self.repo.guardar_estaciones([
            {k: e.get(k) for k in ("codigo_estacion", "nombre", "departamento", "municipio_texto",
                                   "codigo_divipola", "latitud", "longitud", "altitud_m",
                                   "mide_temperatura", "mide_lluvia", "primera_obs", "ultima_obs")}
            for e in por_codigo.values()
        ])
        return {
            "estaciones": len(por_codigo),
            "con_temperatura": sum(e["mide_temperatura"] for e in por_codigo.values()),
            "con_lluvia": sum(e["mide_lluvia"] for e in por_codigo.values()),
            "altitudes_nuevas": len(pendientes) - len(sin_altitud),
            "municipio_por_nombre_aproximado": aproximados,
            "sin_municipio": sin_municipio,
            "sin_altitud": sin_altitud,
        }

    def recolectar(self, variable: str, desde: datetime, hasta: datetime,
                   departamentos: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        codigos = self.repo.codigos_estaciones(variable, departamentos)
        if not codigos:
            raise RuntimeError(f"No hay estaciones de {variable}: corre primero 'estaciones'.")
        registro = self.repo.iniciar_recoleccion(variable, desde, hasta, len(codigos))
        try:
            filas = self.repo.guardar_horarias(self.fuente.horarias(variable, codigos, desde, hasta))
        except Exception as exc:
            self.repo.terminar_recoleccion(registro, "error", 0, str(exc))
            raise
        self.repo.terminar_recoleccion(registro, "ok", filas)
        return {"variable": variable, "estaciones": len(codigos), "horas": filas}

    def recolectar_pendiente(self, hasta: Optional[datetime] = None, desde_si_vacio: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Desde lo último guardado (menos unos días de repaso) hasta ahora."""
        hasta = hasta or datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        resultados = []
        for variable in VARIABLES:
            ultima = self.repo.ultima_hora(variable)
            desde = (ultima - timedelta(days=DIAS_DE_REPASO)) if ultima else desde_si_vacio
            if desde is None:
                raise RuntimeError(f"No hay datos de {variable}: indica --desde para la primera carga.")
            resultados.append(self.recolectar(variable, desde, hasta))
        return resultados

    def consolidar(self, desde: date, hasta: date) -> Dict[str, Any]:
        inicio, fin = inicio_dia_utc(desde), inicio_dia_utc(hasta + timedelta(days=1))
        estaciones = self.repo.estaciones_con_datos(inicio, fin)
        guardados = 0
        for codigo in estaciones:
            dias = [d for d in diarios_de_estacion(codigo, self.repo.horas_de_estacion(codigo, inicio, fin))
                    if desde <= d.fecha_local <= hasta]
            self.repo.guardar_diarios([asdict(d) for d in dias])
            guardados += len(dias)
        return {"estaciones": len(estaciones), "dias": guardados, **self.repo.resumen_diario(desde, hasta)}
