from enum import Enum

class Leccion(str, Enum):
    COSTO_PRODUCCION = "COSTO_PRODUCCION"
    CASA_Y_FINCA = "CASA_Y_FINCA"
    VENDER_NO_ES_COBRAR = "VENDER_NO_ES_COBRAR"
    PAGAR_A_TIEMPO = "PAGAR_A_TIEMPO"
    LLEVAR_EL_FIADO = "LLEVAR_EL_FIADO"
    CADA_SIEMBRA_SU_CUENTA = "CADA_SIEMBRA_SU_CUENTA"
    PLATA_QUE_SE_MUEVE = "PLATA_QUE_SE_MUEVE"
    MARGEN = "MARGEN"
    PRECIO_MINIMO = "PRECIO_MINIMO"
    ESTIMADO = "ESTIMADO"

    @classmethod
    def desde_texto(cls, valor: str) -> "Leccion":
        try:
            return cls(str(valor).strip().upper())
        except ValueError:
            raise ValueError(f"Lección desconocida: '{valor}'.") from None
