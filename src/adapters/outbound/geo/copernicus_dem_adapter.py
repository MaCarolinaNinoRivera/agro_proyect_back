import logging
import math
import os
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

logger = logging.getLogger(__name__)

URL_POR_DEFECTO = "https://copernicus-dem-90m.s3.amazonaws.com"

_ENTORNO_GDAL = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
    "GDAL_HTTP_TIMEOUT": "30",
    "GDAL_HTTP_MAX_RETRY": "3",
}

def ruta_tesela(lat: float, lon: float) -> str:
    """Tesela de 1°x1° que contiene el punto. Se nombra por su esquina suroeste."""
    lat0, lon0 = math.floor(lat), math.floor(lon)
    ns = "N" if lat0 >= 0 else "S"
    ew = "E" if lon0 >= 0 else "W"
    nombre = f"Copernicus_DSM_COG_30_{ns}{abs(lat0):02d}_00_{ew}{abs(lon0):03d}_00_DEM"
    return f"{nombre}/{nombre}.tif"

class CopernicusDemAdapter:
    fuente = "Copernicus DEM GLO-90"

    def __init__(self, url_base: str | None = None):
        self.url_base = (url_base or os.environ.get("COPERNICUS_DEM_URL") or URL_POR_DEFECTO).rstrip("/")

    def altitudes(self, puntos: Sequence[Tuple[str, float, float]]) -> Tuple[Dict[str, float], List[str]]:
        import rasterio

        por_tesela: Dict[str, List[Tuple[str, float, float]]] = defaultdict(list)
        for clave, lat, lon in puntos:
            por_tesela[ruta_tesela(lat, lon)].append((clave, lat, lon))

        remoto = self.url_base.startswith("http")
        resultado: Dict[str, float] = {}
        sin_dato: List[str] = []

        with rasterio.Env(**_ENTORNO_GDAL):
            for tesela, grupo in sorted(por_tesela.items()):
                ruta = f"/vsicurl/{self.url_base}/{tesela}" if remoto else str(Path(self.url_base) / tesela)
                try:
                    with rasterio.open(ruta) as dem:
                        valores = dem.sample([(lon, lat) for _, lat, lon in grupo])
                        for (clave, _, _), valor in zip(grupo, valores):
                            altitud = float(valor[0])
                            if dem.nodata is not None and altitud == dem.nodata:
                                sin_dato.append(clave)
                            else:
                                resultado[clave] = round(altitud, 1)
                except Exception as exc:
                    logger.warning("Tesela %s no disponible (%s puntos): %s", tesela, len(grupo), exc)
                    sin_dato.extend(clave for clave, _, _ in grupo)

        return resultado, sin_dato
