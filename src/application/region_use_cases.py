import math
from typing import Optional

CAPITALES = {
    "05": ("Antioquia", "Medellín", 6.244, -75.581), "08": ("Atlántico", "Barranquilla", 10.969, -74.781),
    "11": ("Bogotá, D.C.", "Bogotá", 4.711, -74.072), "13": ("Bolívar", "Cartagena", 10.391, -75.479),
    "15": ("Boyacá", "Tunja", 5.535, -73.368), "17": ("Caldas", "Manizales", 5.070, -75.514),
    "18": ("Caquetá", "Florencia", 1.614, -75.606), "19": ("Cauca", "Popayán", 2.445, -76.615),
    "20": ("Cesar", "Valledupar", 10.463, -73.253), "23": ("Córdoba", "Montería", 8.748, -75.881),
    "25": ("Cundinamarca", "Bogotá", 4.711, -74.072), "27": ("Chocó", "Quibdó", 5.695, -76.661),
    "41": ("Huila", "Neiva", 2.927, -75.282), "44": ("La Guajira", "Riohacha", 11.544, -72.907),
    "47": ("Magdalena", "Santa Marta", 11.241, -74.199), "50": ("Meta", "Villavicencio", 4.142, -73.627),
    "52": ("Nariño", "Pasto", 1.214, -77.281), "54": ("Norte de Santander", "Cúcuta", 7.894, -72.508),
    "63": ("Quindío", "Armenia", 4.534, -75.681), "66": ("Risaralda", "Pereira", 4.813, -75.696),
    "68": ("Santander", "Bucaramanga", 7.119, -73.123), "70": ("Sucre", "Sincelejo", 9.305, -75.398),
    "73": ("Tolima", "Ibagué", 4.439, -75.232), "76": ("Valle del Cauca", "Cali", 3.452, -76.532),
    "81": ("Arauca", "Arauca", 7.085, -70.759), "85": ("Casanare", "Yopal", 5.338, -72.396),
    "86": ("Putumayo", "Mocoa", 1.146, -76.646), "88": ("San Andrés", "San Andrés", 12.585, -81.701),
    "91": ("Amazonas", "Leticia", -4.215, -69.941), "94": ("Guainía", "Inírida", 3.865, -67.924),
    "95": ("Guaviare", "San José del Guaviare", 2.573, -72.646), "97": ("Vaupés", "Mitú", 1.254, -70.235),
    "99": ("Vichada", "Puerto Carreño", 6.189, -67.486),
}
CENTRALES_CERCANAS = 3
MUY_LEJOS_KM = 400

class RegionNoEncontrada(Exception):
    pass

def _distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """En línea recta (por carretera suele ser bastante más)."""
    a, b, c, d = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((c - a) / 2) ** 2 + math.cos(a) * math.cos(c) * math.sin((d - b) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))

def _r(x, n=1):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)

class RegionUseCases:
    def __init__(self, repo):
        self.repo = repo

    def regiones(self) -> list:
        """Qué departamentos tienen centrales con datos recientes (para colorear el mapa)."""
        c = self.repo.centrales_recientes()
        if c.empty:
            return []
        g = c.groupby("codigo_departamento").agg(centrales=("mercado", "nunique"), productos=("productos", "max"))
        return [{"codigo": str(k).strip(), "centrales": int(v.centrales), "productos": int(v.productos)}
                for k, v in g.iterrows()]

    def region(self, codigo: str, central: Optional[str] = None) -> dict:
        codigo = (codigo or "").strip().zfill(2)
        if codigo not in CAPITALES:
            raise RegionNoEncontrada(codigo)
        departamento, capital, lat, lon = CAPITALES[codigo]

        todas = self.repo.centrales_recientes()
        if not todas.empty:
            todas["codigo_departamento"] = todas.codigo_departamento.astype(str).str.strip()
        propias = todas[todas.codigo_departamento == codigo] if not todas.empty else todas

        if not propias.empty:
            opciones = [{"mercado": r.mercado, "nombre": r.nombre, "ciudad": r.ciudad, "departamento": r.departamento,
                         "productos": int(r.productos), "distancia_km": None}
                        for r in propias.sort_values("productos", ascending=False).itertuples()]
            mensaje = None
        else:
            cercanas = sorted(
                ({"mercado": r.mercado, "nombre": r.nombre, "ciudad": r.ciudad, "departamento": r.departamento,
                  "productos": int(r.productos), "distancia_km": int(round(_distancia_km(lat, lon, r.latitud, r.longitud)))}
                 for r in todas.itertuples() if not (math.isnan(r.latitud) or math.isnan(r.longitud))),
                key=lambda x: x["distancia_km"],
            )
            opciones = cercanas[:CENTRALES_CERCANAS]
            if not opciones:
                mensaje = f"El DANE no tiene centrales mayoristas en {departamento}."
            elif opciones[0]["distancia_km"] > MUY_LEJOS_KM:
                mensaje = (f"El DANE no tiene centrales mayoristas en {departamento}, y la más cercana queda a más de "
                           f"{MUY_LEJOS_KM} km de {capital}. Tómala solo como una referencia lejana: el transporte "
                           f"cambia mucho el precio.")
            else:
                mensaje = f"El DANE no tiene centrales mayoristas en {departamento}. Te mostramos las más cercanas a {capital}."

        elegida = next((o for o in opciones if o["mercado"] == central), opciones[0] if opciones else None)
        productos = []
        if elegida:
            for r in self.repo.precios_central(elegida["mercado"]).itertuples():
                cambio = (r.precio / r.precio_anterior - 1) * 100 if r.precio_anterior else None
                productos.append({
                    "producto": r.producto, "producto_sipsa": r.producto_norm, "grupo": r.grupo,
                    "precio_kg": _r(r.precio, 0), "precio_anterior_kg": _r(r.precio_anterior, 0),
                    "cambio_pct": _r(cambio), "semana": r.semana_inicio,
                })
        return {
            "codigo": codigo, "departamento": departamento, "capital": capital,
            "tiene_centrales": not propias.empty, "mensaje": mensaje,
            "centrales": opciones, "central": elegida, "productos": productos,
        }
