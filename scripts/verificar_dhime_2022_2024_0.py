"""
Verifica si las estaciones IDEAM tienen datos completos en 2022 y 2024.

Revisa cuántos días tiene datos cada estación en cada mes.
No descarga las observaciones de 10 minutos:
agrupa directamente por día en la API.
"""

from pathlib import Path

import pandas as pd
import time
import requests

BASE_URL = "https://www.datos.gov.co/resource/s54a-sgyg.json"

ESTACIONES = [
    "35160020",
    "24035410",
    "35095120",
    "35195060",
    "35235050",
]

ANIOS = [2022, 2024]

PAUSA_SEGUNDOS = 0.5
TIMEOUT_SEGUNDOS = 60
INTENTOS_MAXIMOS = 3


def consultar(parametros: dict) -> list[dict] | None:
    for intento in range(1, 4):
        try:
            respuesta = requests.get(
                BASE_URL,
                params=parametros,
                timeout=120,
            )
            respuesta.raise_for_status()
            datos = respuesta.json()

            if isinstance(datos, list):
                return datos

            print(f"Respuesta inesperada: {datos}")
        except (requests.RequestException, ValueError) as error:
            print(
                f"Intento {intento}/3 fallido: {error}"
            )

        if intento < 3:
            time.sleep(5 * intento)

    return None


def dias_con_datos(codigo_estacion, anio, mes):
    codigo = str(codigo_estacion).zfill(10)

    if mes == 12:
        anio_fin, mes_fin = anio + 1, 1
    else:
        anio_fin, mes_fin = anio, mes + 1

    parametros = {
        "$select": "date_trunc_ymd(fechaobservacion) AS fecha",
        "$where": (
            f"codigoestacion = '{codigo}' "
            f"AND fechaobservacion >= '{anio}-{mes:02d}-01T00:00:00' "
            f"AND fechaobservacion < "
            f"'{anio_fin}-{mes_fin:02d}-01T00:00:00'"
        ),
        "$group": "fecha",
        "$limit": 31,
    }

    datos = consultar(parametros)

    if datos is None:
        return None

    return len(datos)


def main() -> None:
    resultados = []

    for codigo in ESTACIONES:
        for anio in ANIOS:
            for mes in range(1, 13):
                dias = dias_con_datos(codigo, anio, mes)

                resultados.append(
                    {
                        "codigoestacion": str(codigo).zfill(10),
                        "anio": anio,
                        "mes": mes,
                        "dias_con_datos": dias,
                        "estado_consulta": (
                            "ERROR" if dias is None
                            else "SIN_DATOS" if dias == 0
                            else "OK"
                        ),
                    }
                )

    dataframe = pd.DataFrame(resultados)
    salida = Path("output/verificacion_dhime_2022_2024.csv")
    salida.parent.mkdir(parents=True, exist_ok=True)
    dataframe.to_csv(salida, index=False, encoding="utf-8-sig")

    print(f"[OK] Archivo generado: {salida}")
    print(dataframe.to_string(index=False))


if __name__ == "__main__":
    main()
