from typing import Optional

LARGO_MAXIMO_MOTIVO = 200

MOTIVOS_SUGERIDOS = (
    "Lo anoté dos veces",
    "Me equivoqué en la cantidad o el precio",
    "Me equivoqué de producto o de lote",
    "Eso no pasó",
)

class YaAnulado(ValueError):
    def __init__(self, que: str = "Este registro"):
        super().__init__(f"{que} ya estaba anulado.")

def validar_motivo_anulacion(motivo: Optional[str]) -> str:
    limpio = " ".join((motivo or "").split())
    if len(limpio) < 3:
        raise ValueError("Cuéntanos en pocas palabras por qué lo anulas. Ej: 'lo anoté dos veces'.")
    if len(limpio) > LARGO_MAXIMO_MOTIVO:
        raise ValueError(f"El motivo no puede pasar de {LARGO_MAXIMO_MOTIVO} letras.")
    return limpio
