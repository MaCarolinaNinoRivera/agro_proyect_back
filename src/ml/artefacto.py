import gzip
import hashlib
import json

import lightgbm as lgb

FORMATO = 1

def empaquetar(modelos: dict, categorias: dict, variables: list, umbrales: dict,
               escalas: dict | None = None, rangos: dict | None = None) -> tuple[bytes, str]:
    """modelos: {horizonte: {"medio": Booster, "p10": Booster, "p90": Booster}}"""
    contenido = {
        "formato": FORMATO,
        "variables": variables,
        "categorias": categorias,
        "umbrales": umbrales,
        "escalas": {str(h): e for h, e in (escalas or {}).items()},
        "rangos": {str(h): f for h, f in (rangos or {}).items()},
        "modelos": {str(h): {k: b.model_to_string() for k, b in m.items()} for h, m in modelos.items()},
    }
    datos = gzip.compress(json.dumps(contenido).encode("utf-8"), compresslevel=6)
    return datos, hashlib.sha256(datos).hexdigest()

def desempaquetar(datos: bytes, sha256_esperado: str | None = None) -> dict:
    if sha256_esperado and hashlib.sha256(datos).hexdigest() != sha256_esperado:
        raise ValueError("El artefacto del modelo no coincide con su huella digital: no se usa.")
    contenido = json.loads(gzip.decompress(datos).decode("utf-8"))
    if contenido.get("formato") != FORMATO:
        raise ValueError(f"Formato de artefacto no soportado: {contenido.get('formato')}")
    contenido["modelos"] = {
        int(h): {k: lgb.Booster(model_str=s) for k, s in m.items()} for h, m in contenido["modelos"].items()
    }
    return contenido
