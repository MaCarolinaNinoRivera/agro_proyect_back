import math
from typing import Any, Dict, List, Optional

import pandas as pd
from sqlalchemy import text

from src.application.errors import DatosInvalidos

RADIOS_KM = (100, 200, 300, 500)
OPCIONES = 5
SEMANAS = 3

def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """En línea recta (fórmula del haverseno). Por carretera suele ser bastante más."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))

def _valida(v) -> bool:
    return v is not None and not (isinstance(v, float) and math.isnan(v))

def comparar(central_propia: Optional[str], origen: Optional[tuple], semana: pd.DataFrame, radio_km: int) -> Dict[str, Any]:
    """
    semana: un producto en todas las centrales, en su última semana publicada
    (mercado_norm, mercado, ciudad, precio, latitud, longitud).
    """
    filas = []
    for r in semana.itertuples():
        d = (distancia_km(origen[0], origen[1], r.latitud, r.longitud)
             if origen and _valida(r.latitud) and _valida(r.longitud) else None)
        filas.append({"mercado": r.mercado_norm, "nombre": r.mercado, "ciudad": r.ciudad,
                      "precio": round(float(r.precio)), "distancia_km": round(d) if d is not None else None})
    suya = next((f for f in filas if f["mercado"] == central_propia), None)
    cercanas = sorted(
        (f for f in filas if f["mercado"] != central_propia and f["distancia_km"] is not None and f["distancia_km"] <= radio_km),
        key=lambda f: -f["precio"],
    )[:OPCIONES]
    for f in cercanas:
        f["diferencia"] = f["precio"] - suya["precio"] if suya else None
    mejor = next((f for f in cercanas if suya is None or f["precio"] > suya["precio"]), None)
    return {"su_central": suya, "opciones": cercanas, "mejor": mejor}

class DondeVenderUseCases:
    def __init__(self, visual):
        """visual: VisualUseCases (sus productos, su ciudad y su central, como en Panorama)."""
        self.visual = visual
        self.repo = visual.repo

    def _origen(self, ciudad: Optional[str]) -> Optional[tuple]:
        if not ciudad:
            return None
        d = pd.read_sql(text("""
            SELECT latitud::float AS lat, longitud::float AS lon FROM mercado.ciudades_geo
            WHERE ciudad_norm = mercado.normalizar_mercado(:c) LIMIT 1
        """), self.repo.engine, params={"c": ciudad})
        if d.empty or not _valida(d.lat.iloc[0]):
            return None
        return float(d.lat.iloc[0]), float(d.lon.iloc[0])

    def calcular(self, usuario_id: str, radio_km: int = 300, ciudad: Optional[str] = None,
                 mercado: Optional[str] = None) -> Dict[str, Any]:
        if radio_km not in RADIOS_KM:
            raise DatosInvalidos(f"La distancia debe ser una de: {', '.join(map(str, RADIOS_KM))} km.")
        base = self.visual.pronosticos.pronosticos(usuario_id, 1, None, False, ciudad, mercado, "lightgbm_semanal_central")
        central = next((m["mercado"] for m in base["mercados_disponibles"] if m["nombre"] == base["mercado"]), None)
        origen = self._origen(base.get("ciudad"))

        productos: List[dict] = []
        for nombre, p, _ in self.visual._mis_productos_sipsa(base, solo_mios=True, central=central):
            if not p:
                productos.append({"producto": nombre, "tiene_datos": False,
                                  "mensaje": "No encontramos este producto en los boletines del DANE."})
                continue
            d = self.repo.ultimas_semanas(p, semanas=SEMANAS)
            if d.empty:
                productos.append({"producto": nombre, "producto_sipsa": p, "tiene_datos": False,
                                  "mensaje": "Ninguna central lo reportó en las últimas semanas."})
                continue
            ultima = d.semana_inicio.max()
            productos.append({
                "producto": nombre, "producto_sipsa": p, "tiene_datos": True, "semana": str(ultima),
                **comparar(central, origen, d[d.semana_inicio == ultima], radio_km),
            })
        productos.sort(key=lambda x: (not x.get("mejor"), -((x.get("mejor") or {}).get("diferencia") or 0), x["producto"]))
        return {
            "ciudad": base.get("ciudad"), "mercado": base.get("mercado"), "radio_km": radio_km, "radios": list(RADIOS_KM),
            "sin_ubicacion": origen is None, "productos": productos,
            "aviso": ("Son precios mayoristas promedio de cada central, y la distancia es en línea recta (por carretera "
                      "suele ser más). Llevar el producto cuesta flete, tiempo y pérdidas en el camino: una diferencia "
                      "pequeña casi nunca paga el viaje."),
        }
