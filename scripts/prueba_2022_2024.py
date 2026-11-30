
import requests

BASE_URL = "https://www.datos.gov.co/resource/s54a-sgyg.json"

for codigo in ["35160020", "0035160020"]:
    parametros = {
        "$select": "codigoestacion, fechaobservacion, valorobservado",
        "$where": (
            f"codigoestacion = '{codigo}' "
            "AND fechaobservacion >= '2022-01-01T00:00:00' "
            "AND fechaobservacion < '2023-01-01T00:00:00'"
        ),
        "$limit": 3,
        "$order": "fechaobservacion ASC",
    }

    try:
        respuesta = requests.get(
            BASE_URL, params=parametros, timeout=60
        )

        print(f"\nCódigo probado: {codigo}")
        print(f"HTTP: {respuesta.status_code}")
        print(f"URL: {respuesta.url}")
        print(f"Respuesta: {respuesta.text[:1500]}")

        respuesta.raise_for_status()

    except requests.RequestException as error:
        print(f"Error de consulta: {error}")
