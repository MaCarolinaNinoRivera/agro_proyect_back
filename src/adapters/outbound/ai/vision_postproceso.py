def area(caja: dict) -> float:
    return max(0, caja["x2"] - caja["x1"]) * max(0, caja["y2"] - caja["y1"])

def fraccion_dentro(pequena: dict, grande: dict) -> float:
    """Qué fracción de 'pequena' queda dentro de 'grande' (0 a 1)."""
    ancho = max(0, min(pequena["x2"], grande["x2"]) - max(pequena["x1"], grande["x1"]))
    alto = max(0, min(pequena["y2"], grande["y2"]) - max(pequena["y1"], grande["y1"]))
    a = area(pequena)
    return (ancho * alto) / a if a else 0.0

def _expandir(caja: dict, margen: float) -> dict:
    dx = (caja["x2"] - caja["x1"]) * margen
    dy = (caja["y2"] - caja["y1"]) * margen
    return {"x1": caja["x1"] - dx, "y1": caja["y1"] - dy,
            "x2": caja["x2"] + dx, "y2": caja["y2"] + dy}

def _se_tocan(a: dict, b: dict) -> bool:
    return a["x1"] < b["x2"] and b["x1"] < a["x2"] and a["y1"] < b["y2"] and b["y1"] < a["y2"]

def agrupar_cajas(detecciones: list, margen: float = 0.3) -> list:
    """Une en un grupo las cajas del mismo producto que se solapan o están cerca."""
    grupos = [dict(d, caja=dict(d["caja"])) for d in detecciones]
    hubo_cambios = True
    while hubo_cambios:
        hubo_cambios = False
        for i in range(len(grupos)):
            for j in range(i + 1, len(grupos)):
                a, b = grupos[i], grupos[j]
                if a["objeto"] != b["objeto"]:
                    continue
                if _se_tocan(_expandir(a["caja"], margen), _expandir(b["caja"], margen)):
                    a["caja"] = {
                        "x1": min(a["caja"]["x1"], b["caja"]["x1"]),
                        "y1": min(a["caja"]["y1"], b["caja"]["y1"]),
                        "x2": max(a["caja"]["x2"], b["caja"]["x2"]),
                        "y2": max(a["caja"]["y2"], b["caja"]["y2"]),
                    }
                    a["confianza"] = max(a["confianza"], b["confianza"])
                    grupos.pop(j)
                    hubo_cambios = True
                    break
            if hubo_cambios:
                break
    return sorted(grupos, key=lambda d: d["confianza"], reverse=True)

def quitar_contenidas(detecciones: list, umbral: float = 0.6) -> list:
    """Quita detecciones pequeñas que caen casi dentro de un grupo grande de OTRO producto."""
    conservadas = []
    for d in detecciones:
        contenida = any(
            otra is not d
            and otra["objeto"] != d["objeto"]
            and area(otra["caja"]) > area(d["caja"]) * 1.5
            and fraccion_dentro(d["caja"], otra["caja"]) >= umbral
            for otra in detecciones
        )
        if not contenida:
            conservadas.append(d)
    return conservadas
