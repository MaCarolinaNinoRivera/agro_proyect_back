from __future__ import annotations

import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from src.domain.clima_entities import Campo
from src.ports.outbound.pronostico_meteorologico_port import PasoNoDisponible

logger = logging.getLogger(__name__)

BUSQUEDA = (
    ":(?:TMP|RH|TMAX|TMIN):2 m above ground:"
    "|:(?:UGRD|VGRD):10 m above ground:"
    "|:APCP:surface:"
    "|:TCDC:entire atmosphere:"
    "|:DSWRF:surface:"
)
BUSQUEDA_ALTITUD = ":HGT:surface:"

PARAMETROS = {
    (0, 0, 0): "tmp",
    (0, 0, 4): "tmax",
    (0, 0, 5): "tmin",
    (0, 1, 1): "rh",
    (0, 2, 2): "u",
    (0, 2, 3): "v",
    (0, 1, 8): "lluvia",
    (0, 6, 1): "nubosidad",
    (0, 4, 7): "radiacion",
    (0, 4, 192): "radiacion",
    (0, 3, 5): "altitud",
}
EN_KELVIN = {"tmp", "tmax", "tmin"}
TIPOS_ESTADISTICOS = {0: "avg", 1: "accum", 2: "max", 3: "min"}
DESCARGAS_EN_PARALELO = 4
REINTENTOS_DESCARGA = 3

def _indices(gid, puntos: Sequence[Tuple[str, float, float]]) -> Dict[str, int]:
    """Posición en el arreglo de valores del punto de malla más cercano a cada municipio."""
    import eccodes

    if eccodes.codes_get(gid, "gridType") != "regular_ll":
        raise ValueError("Se esperaba una malla regular de latitud y longitud.")
    ni = eccodes.codes_get(gid, "Ni")
    nj = eccodes.codes_get(gid, "Nj")
    lat0 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
    lon0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
    di = eccodes.codes_get(gid, "iDirectionIncrementInDegrees")
    dj = eccodes.codes_get(gid, "jDirectionIncrementInDegrees")
    hacia_el_norte = eccodes.codes_get(gid, "jScansPositively") == 1

    indices = {}
    for codigo, lat, lon in puntos:
        fila = round((lat - lat0) / dj) if hacia_el_norte else round((lat0 - lat) / dj)
        columna = round(((lon - lon0) % 360) / di) % ni
        if not 0 <= fila < nj:
            raise ValueError(f"El municipio {codigo} queda fuera de la malla.")
        indices[codigo] = fila * ni + columna
    return indices

def leer_grib(ruta: Path, puntos: Sequence[Tuple[str, float, float]]) -> List[Campo]:
    """Todos los mensajes conocidos del archivo, reducidos a los puntos y en unidades finales."""
    import eccodes

    campos: List[Campo] = []
    indices: Optional[Dict[str, int]] = None
    with open(ruta, "rb") as archivo:
        while True:
            gid = eccodes.codes_grib_new_from_file(archivo)
            if gid is None:
                break
            try:
                clave = tuple(eccodes.codes_get(gid, k) for k in ("discipline", "parameterCategory", "parameterNumber"))
                variable = PARAMETROS.get(clave)
                if variable is None:
                    continue
                eccodes.codes_set(gid, "stepUnits", "h")
                if eccodes.codes_is_defined(gid, "typeOfStatisticalProcessing"):
                    tipo = TIPOS_ESTADISTICOS.get(eccodes.codes_get(gid, "typeOfStatisticalProcessing"))
                    if tipo is None:
                        continue
                else:
                    tipo = "instant"
                if indices is None:
                    indices = _indices(gid, puntos)
                todos = eccodes.codes_get_values(gid)
                restar = 273.15 if variable in EN_KELVIN else 0.0
                campos.append(Campo(
                    variable=variable,
                    tipo=tipo,
                    inicio_h=int(eccodes.codes_get(gid, "startStep")),
                    fin_h=int(eccodes.codes_get(gid, "endStep")),
                    valores={codigo: float(todos[i]) - restar for codigo, i in indices.items()},
                ))
            finally:
                eccodes.codes_release(gid)
    return campos

class GfsHerbieAdapter:
    modelo = "gfs"

    def __init__(self, directorio: Optional[str] = None, conservar_grib: bool = False):
        base = directorio or os.environ.get("GRIB_DIR") or str(Path(tempfile.gettempdir()) / "grib")
        self.directorio = Path(base)
        self.conservar_grib = conservar_grib

    def _herbie(self, corrida: datetime, paso_h: int):
        from herbie import Herbie

        return Herbie(
            corrida.replace(tzinfo=None),
            model="gfs",
            product="pgrb2.0p25",
            fxx=paso_h,
            priority=["aws"],
            save_dir=self.directorio,
            verbose=False,
        )

    def disponible(self, corrida: datetime, paso_h: int) -> bool:
        try:
            return self._herbie(corrida, paso_h).grib is not None
        except Exception as exc:
            logger.warning("No se pudo consultar GFS %s f%03d: %s", corrida, paso_h, exc)
            return False

    def _descargar(self, corrida: datetime, paso_h: int) -> Path:
        busqueda = BUSQUEDA_ALTITUD if paso_h == 0 else BUSQUEDA
        ultimo_error: Optional[Exception] = None
        for intento in range(1, REINTENTOS_DESCARGA + 1):
            try:
                h = self._herbie(corrida, paso_h)
                if h.grib is None:
                    raise PasoNoDisponible(f"f{paso_h:03d} no está publicado")
                h.download(busqueda, verbose=False)
                ruta = Path(h.get_localFilePath(busqueda))
                if ruta.exists() and ruta.stat().st_size > 0:
                    return ruta
                raise PasoNoDisponible(f"f{paso_h:03d}: la descarga quedó vacía")
            except PasoNoDisponible:
                raise
            except Exception as exc:
                ultimo_error = exc
                time.sleep(2 * intento)
        raise PasoNoDisponible(f"f{paso_h:03d}: no se pudo descargar ({ultimo_error})")

    def leer_corrida(
        self, corrida: datetime, pasos_h: Sequence[int], puntos: Sequence[Tuple[str, float, float]]
    ) -> List[Campo]:
        rutas: Dict[int, Path] = {}
        faltantes: List[str] = []
        with ThreadPoolExecutor(max_workers=DESCARGAS_EN_PARALELO) as grupo:
            futuros = {grupo.submit(self._descargar, corrida, p): p for p in pasos_h}
            for futuro in as_completed(futuros):
                try:
                    rutas[futuros[futuro]] = futuro.result()
                except PasoNoDisponible as exc:
                    faltantes.append(str(exc))
        if faltantes:
            self._borrar(rutas.values())
            raise PasoNoDisponible("; ".join(sorted(faltantes)[:5]))

        campos: List[Campo] = []
        try:
            for paso in sorted(rutas):
                campos.extend(leer_grib(rutas[paso], puntos))
        finally:
            self._borrar(rutas.values())
        return campos

    def _borrar(self, rutas) -> None:
        if self.conservar_grib:
            return
        for ruta in rutas:
            try:
                Path(ruta).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("No se pudo borrar %s: %s", ruta, exc)

    def limpiar(self, dias: int) -> int:
        """Restos de corridas interrumpidas: los archivos se borran normalmente al leerlos."""
        if not self.directorio.exists():
            return 0
        limite = time.time() - dias * 86400
        borrados = 0
        for ruta in self.directorio.rglob("*"):
            if ruta.is_file() and ruta.stat().st_mtime < limite:
                ruta.unlink(missing_ok=True)
                borrados += 1
        return borrados
