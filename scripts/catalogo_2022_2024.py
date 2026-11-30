
import requests

URL = "https://www.datos.gov.co/resource/hp9r-jxuu.json"

codigos = [
    "35160020",
    "24035410",
    "35095120",
    "35195060",
    "35235050",
]

for codigo in codigos:
    codigo10 = codigo.zfill(10)

    params = {
        "$select": "codigo,nombre,estado,municipio,departamento",
        "$where": f"codigo = '{codigo10}'",
        "$limit": 10,
    }

    try:
        r = requests.get(URL, params=params, timeout=30)
        r.raise_for_status()
        print(f"\nBuscando {codigo} / {codigo10}")
        print(r.json())
    except requests.RequestException as e:
        print(f"Error para {codigo}: {e}")
