from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TUNJA_LAT = 5.539880
TUNJA_LON = -73.355539

DIRECTORIO_GRIB = Path(os.environ.get("GRIB_DIR", Path(tempfile.gettempdir()) / "grib"))

def ok(mensaje: str) -> None:
    print(f"  [OK]    {mensaje}")

def falla(mensaje: str) -> None:
    print(f"  [FALLA] {mensaje}")

def probar_librerias() -> bool:
    print("1. Librerías")
    try:
        import cfgrib
        import eccodes
        import herbie
        import xarray

        ok(f"eccodes {eccodes.codes_get_api_version()} (binario incluido en el paquete de pip)")
        ok(f"cfgrib {cfgrib.__version__}")
        ok(f"xarray {xarray.__version__}")
        ok(f"herbie {herbie.__version__}")
        return True
    except Exception as error:
        falla(f"No se pudieron cargar las librerías: {error!r}")
        return False

def probar_lectura_local() -> bool:
    print("2. Lectura de un GRIB sin red")
    try:
        import eccodes
        import numpy as np
        import xarray as xr

        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "prueba.grib2"

            mensaje = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
            try:
                eccodes.codes_set(mensaje, "Ni", 360)
                eccodes.codes_set(mensaje, "Nj", 181)
                eccodes.codes_set(mensaje, "iDirectionIncrementInDegrees", 1.0)
                eccodes.codes_set(mensaje, "jDirectionIncrementInDegrees", 1.0)
                eccodes.codes_set(mensaje, "latitudeOfFirstGridPointInDegrees", 90.0)
                eccodes.codes_set(mensaje, "longitudeOfFirstGridPointInDegrees", 0.0)
                eccodes.codes_set(mensaje, "latitudeOfLastGridPointInDegrees", -90.0)
                eccodes.codes_set(mensaje, "longitudeOfLastGridPointInDegrees", 359.0)
                eccodes.codes_set(mensaje, "shortName", "2t")
                eccodes.codes_set_values(mensaje, np.full(360 * 181, 285.15))
                with open(ruta, "wb") as archivo:
                    eccodes.codes_write(mensaje, archivo)
            finally:
                eccodes.codes_release(mensaje)

            ds = xr.open_dataset(ruta, engine="cfgrib", backend_kwargs={"indexpath": ""})
            variable = next(iter(ds.data_vars))
            valor = float(
                ds[variable].sel(latitude=TUNJA_LAT, longitude=TUNJA_LON % 360, method="nearest")
            )
            ds.close()

        if abs(valor - 285.15) > 0.01:
            falla(f"Se leyó {valor} K y se esperaba 285.15 K")
            return False
        ok(f"GRIB creado y leído con xarray: variable '{variable}', {valor - 273.15:.1f} °C en Tunja")
        return True
    except Exception as error:
        falla(f"No se pudo leer el GRIB local: {error!r}")
        return False

def probar_descarga_gfs() -> bool:
    print("3. Descarga real de GFS desde AWS")
    try:
        from herbie import Herbie

        ayer = datetime.now(timezone.utc).date() - timedelta(days=1)
        corrida = datetime(ayer.year, ayer.month, ayer.day, 0, tzinfo=None)

        DIRECTORIO_GRIB.mkdir(parents=True, exist_ok=True)
        h = Herbie(
            corrida,
            model="gfs",
            product="pgrb2.0p25",
            fxx=24,
            priority=["aws"],
            save_dir=DIRECTORIO_GRIB,
            verbose=False,
        )
        ds = h.xarray(":TMP:2 m above ground", remove_grib=True)
        valor_k = float(
            ds["t2m"].sel(latitude=TUNJA_LAT, longitude=TUNJA_LON % 360, method="nearest")
        )
        ds.close()

        valor_c = valor_k - 273.15
        if not -10 <= valor_c <= 35:
            falla(f"Temperatura fuera de rango para Tunja: {valor_c:.1f} °C")
            return False
        ok(
            f"GFS {corrida:%Y-%m-%d} 00 UTC + 24 h: {valor_c:.1f} °C en la celda de Tunja "
            "(sin corregir por altitud)"
        )
        return True
    except Exception as error:
        falla(
            "No se pudo descargar GFS. Si es un error de conexión, falta la salida a "
            f"noaa-gfs-bdp-pds.s3.amazonaws.com. Detalle: {error!r}"
        )
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica la lectura de pronósticos GRIB.")
    parser.add_argument("--red", action="store_true", help="también descarga un GFS real de AWS")
    args = parser.parse_args()

    resultados = [probar_librerias()]
    if resultados[0]:
        resultados.append(probar_lectura_local())
        if args.red:
            resultados.append(probar_descarga_gfs())

    todo_bien = all(resultados)
    print("\nResultado:", "entorno listo" if todo_bien else "hay pruebas que fallaron")
    return 0 if todo_bien else 1

if __name__ == "__main__":
    sys.exit(main())
