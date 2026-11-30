"""
Experimento de clima · paso 1: lluvia y temperatura diarias de cada zona productora.

Fuente: reanálisis ERA5 / ERA5-Land (Copernicus), a través de la API de historia de Open-Meteo:
una consulta por punto, desde 1991 (1991–2020 sirve para calcular lo "normal" de cada época).

Se usa el modelo POR DEFECTO de Open-Meteo: con models=era5_land la API devuelve la temperatura
pero NO la lluvia (todos los días vacíos). Cada punto se valida: si le falta más del 1 % de la
lluvia o de la temperatura, se prueba otro modelo, y si tampoco sirve el script se detiene sin
guardar nada.

    python scripts/descargar_clima_zonas.py

Genera output/clima/clima_diario_zonas.csv  (zona, fecha, lluvia_mm, tmin, tmax)

Condiciones de uso: el servicio gratuito de Open-Meteo es para uso NO comercial. Sirve para este
experimento; para producción habría que usar su plan comercial o descargar ERA5-Land de Copernicus.
"""

import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

URL = "https://archive-api.open-meteo.com/v1/archive"
MODELOS = (None, "era5")          # None = el modelo por defecto (el que sí trae la lluvia)
MAXIMO_FALTANTE = 0.01            # más del 1 % de días vacíos: el punto no sirve
PAUSA_ENTRE_PUNTOS = 10           # segundos: cada consulta pide 35 años y el servicio gratuito lo cuenta como mucho
DESDE = "1991-01-01"
SALIDA = Path("output/clima/clima_diario_zonas.csv")

# Cada zona es el promedio de unos pocos puntos (coordenadas aproximadas de cada municipio)
ZONAS = {
    "altiplano_papa": [("Ventaquemada", 5.366, -73.522), ("Tunja", 5.535, -73.368), ("Villapinzón", 5.216, -73.597)],
    "tota_cebolla": [("Aquitania", 5.519, -72.884), ("Tota", 5.560, -72.986)],
    "ricaurte_tomate": [("Sutamarchán", 5.620, -73.620), ("Villa de Leyva", 5.633, -73.524)],
}


def _pedir(params: dict) -> pd.DataFrame:
    """Una consulta, con esperas largas si el servicio pide calma (error 429)."""
    for intento in range(1, 6):
        try:
            r = requests.get(URL, params=params, timeout=180)
            if r.status_code == 429:
                espera = 60 * intento
                print(f"      el servicio pide calma (429): espero {espera} s…")
                time.sleep(espera)
                continue
            r.raise_for_status()
            d = r.json()["daily"]
            return pd.DataFrame({"fecha": pd.to_datetime(d["time"]), "lluvia_mm": d["precipitation_sum"],
                                 "tmin": d["temperature_2m_min"], "tmax": d["temperature_2m_max"]})
        except requests.HTTPError as error:
            raise RuntimeError(f"{error} · {r.text[:200]}")
        except Exception as error:
            print(f"      intento {intento} falló: {error}")
            time.sleep(15 * intento)
    raise RuntimeError("El servicio no respondió tras 5 intentos")


def descargar_punto(lat: float, lon: float, hasta: str) -> tuple[pd.DataFrame, str]:
    base = {"latitude": lat, "longitude": lon, "start_date": DESDE, "end_date": hasta,
            "daily": "precipitation_sum,temperature_2m_min,temperature_2m_max", "timezone": "America/Bogota"}
    problemas = []
    for modelo in MODELOS:
        nombre = modelo or "por defecto"
        try:
            df = _pedir({**base, **({"models": modelo} if modelo else {})})
        except RuntimeError as error:
            problemas.append(f"{nombre}: {error}")
            continue
        faltante = {v: float(df[v].isna().mean()) for v in ("lluvia_mm", "tmin")}
        if max(faltante.values()) <= MAXIMO_FALTANTE:
            return df, nombre
        problemas.append(f"{nombre}: le falta " + ", ".join(f"{v} {f:.0%}" for v, f in faltante.items()))
        time.sleep(PAUSA_ENTRE_PUNTOS)
    raise RuntimeError(f"Ningún modelo sirvió para ({lat}, {lon}): " + " · ".join(problemas))


def main() -> int:
    hasta = (date.today() - timedelta(days=7)).isoformat()   # ERA5 se publica con unos días de retraso
    zonas = []
    for zona, puntos in ZONAS.items():
        print(f"{zona}:")
        series = []
        for nombre, lat, lon in puntos:
            try:
                df, modelo = descargar_punto(lat, lon, hasta)
            except RuntimeError as error:
                print(f"\n❌ {nombre}: {error}\nNo se guardó nada: con un punto vacío, el experimento no sería válido.")
                return 1
            print(f"   {nombre:<15} {len(df):>6} días · modelo {modelo} · "
                  f"sin lluvia {int(df.lluvia_mm.isna().sum())} · sin temperatura {int(df.tmin.isna().sum())}")
            series.append(df.set_index("fecha"))
            time.sleep(PAUSA_ENTRE_PUNTOS)
        promedio = pd.concat(series).groupby(level=0).mean().reset_index()
        zonas.append(promedio.assign(zona=zona))

    clima = pd.concat(zonas)[["zona", "fecha", "lluvia_mm", "tmin", "tmax"]]
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    clima.to_csv(SALIDA, index=False)
    print(f"\n[OK] {SALIDA} · {len(clima)} filas")

    # Para comparar con lo que ya sabemos (Toquilla, en la cuenca de Tota, ~1.100 mm al año)
    # min_count: un año sin datos queda vacío, no en "0 mm"
    anual = clima.assign(anio=clima.fecha.dt.year).groupby(["zona", "anio"]).lluvia_mm.sum(min_count=300).unstack(0)
    print("\nLluvia anual por zona (mm), últimos años:")
    print(anual.tail(6).round(0).to_string())
    print("\nTemperatura mínima más baja de cada año (°C):")
    print(clima.assign(anio=clima.fecha.dt.year).groupby(["zona", "anio"]).tmin.min().unstack(0).tail(6).round(1).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
