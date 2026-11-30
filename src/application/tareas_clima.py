from datetime import date
from typing import List, Optional

from src.application.errors import DatosInvalidos

TIPOS = {
    "historia_ideam": "Historia del IDEAM",
    "historia_gfs": "Pronósticos pasados (GFS)",
    "recalcular_mi_clima": "Recalcular Mi clima",
}
DESDE_MINIMO = {"historia_ideam": date(2010, 1, 1), "historia_gfs": date(2021, 3, 1)}
DIAS_MAXIMOS = {"historia_ideam": 366 * 12, "historia_gfs": 366 * 3}
MINUTOS_MAXIMOS_POR_PASO = {"historia_ideam": 6 * 60, "historia_gfs": 24 * 60, "recalcular_mi_clima": 30}

def validar(tipo: str, desde: Optional[date], hasta: Optional[date], hoy: date,
            departamentos: Optional[List[str]] = None) -> None:
    if tipo not in TIPOS:
        raise DatosInvalidos(f"Tipo de tarea desconocido: {tipo}.")
    if departamentos and tipo != "historia_ideam":
        raise DatosInvalidos("Los departamentos solo aplican a la historia del IDEAM.")
    if tipo == "recalcular_mi_clima":
        return
    if not desde or not hasta:
        raise DatosInvalidos("Indica la fecha de inicio y la de fin.")
    if desde >= hasta:
        raise DatosInvalidos("La fecha de inicio debe ser anterior a la de fin.")
    if hasta > hoy:
        raise DatosInvalidos("La fecha de fin no puede ser futura.")
    if desde < DESDE_MINIMO[tipo]:
        raise DatosInvalidos(f"{TIPOS[tipo]}: no hay datos antes de {DESDE_MINIMO[tipo]:%d/%m/%Y}.")
    if (hasta - desde).days > DIAS_MAXIMOS[tipo]:
        raise DatosInvalidos(f"{TIPOS[tipo]}: el rango máximo por tarea es de {DIAS_MAXIMOS[tipo] // 366} años. "
                             "Divídelo en varias tareas.")

def pasos(tipo: str, desde: Optional[date], hasta: Optional[date],
          departamentos: Optional[List[str]] = None) -> List[List[str]]:
    """
    (módulo, argumentos...) de cada paso. Todos se pueden repetir: lo ya cargado se salta o se actualiza.
    Historia del IDEAM: además de traer los datos, revisa las estaciones (marca las de ubicación dudosa)
    y asigna la estación de referencia a cada municipio; sin eso, un departamento nuevo no tendría
    "anoche" ni "lo normal" en Mi clima.
    """
    d, h = (desde.isoformat() if desde else None), (hasta.isoformat() if hasta else None)
    dep = ["--departamentos", *departamentos] if departamentos else []
    if tipo == "historia_ideam":
        return [
            ["src.jobs.observaciones_ideam", "estaciones", "--desde", d, "--hasta", h, *dep],
            ["src.jobs.observaciones_ideam", "recolectar", "--desde", d, "--hasta", h, *dep],
            ["src.jobs.observaciones_ideam", "diario", "--desde", d, "--hasta", h],
            ["src.jobs.validar_pronostico", "informe"],
            ["src.jobs.validar_pronostico", "asignar"],
            ["src.jobs.mi_clima"],
        ]
    if tipo == "historia_gfs":
        return [["src.jobs.pronostico_clima", "rellenar", "--desde", d, "--hasta", h]]
    return [["src.jobs.mi_clima"]]
