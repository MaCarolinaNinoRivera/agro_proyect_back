from datetime import date
from typing import Any, Callable, Dict, List, Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.core.logger import logger
from src.domain.alertas import (
    Alerta,
    alerta_deuda,
    alerta_fiado,
    alerta_inventario,
    alertas_de_precio,
    seleccionar,
    TOPE_NUEVAS,
)

ProveedorPrecios = Callable[[str], Dict[str, Any]]
SEMANAS_PARA_PRECIOS = 27

class AlertasUseCases:
    """
    Revisa las seis reglas, crea las alertas nuevas (sin repetir, pocas, con datos vigentes)
    y lleva su estado: nueva → vista → atendida.
    """

    def __init__(self, repo, precios: Optional[ProveedorPrecios] = None, siembras=None):
        """siembras: SiembraUseCases, para sugerir el objetivo con el costo por kilo de la siembra."""
        self.repo = repo
        self.precios = precios
        self.siembras = siembras

    def revisar(self, usuario_id: str, hoy: Optional[date] = None) -> Dict[str, Any]:
        hoy = hoy or date.today()
        candidatas: List[Alerta] = []

        for f in self.repo.fiados_por_cobrar(usuario_id):
            if (a := alerta_fiado(f, hoy)):
                candidatas.append(a)
        for d in self.repo.deudas_con_fecha(usuario_id):
            if (a := alerta_deuda(d, hoy)):
                candidatas.append(a)
        for i in self.repo.inventario(usuario_id):
            if (a := alerta_inventario(i, hoy)):
                candidatas.append(a)
        candidatas += self._de_precios(usuario_id, hoy)

        cupo = max(0, TOPE_NUEVAS - self.repo.creadas_hoy(usuario_id))
        nuevas = seleccionar(candidatas, self.repo.claves(usuario_id), tope=cupo) if cupo else []
        creadas = self.repo.guardar(usuario_id, nuevas) if nuevas else []
        return {"nuevas": len(creadas), "alertas": creadas, "pendientes": self.repo.contar_nuevas(usuario_id)}

    def _de_precios(self, usuario_id: str, hoy: date) -> List[Alerta]:
        """Las tres de precio. Si no hay proveedor o falla, las demás alertas siguen funcionando."""
        if self.precios is None:
            return []
        try:
            panorama = self.precios(usuario_id)
        except Exception as error:
            logger.warning("Alertas: no se pudieron leer los precios del usuario %s: %s", usuario_id, error)
            return []
        objetivos = self.repo.objetivos_activos(usuario_id)
        resultado: List[Alerta] = []
        for tarjeta in panorama.get("productos", []):
            propios = [o for o in objetivos if o["producto"].lower() == tarjeta["producto"].lower()]
            resultado += alertas_de_precio(tarjeta, propios, hoy, panorama.get("mercado"))
        return resultado

    def revisar_todos(self, hoy: Optional[date] = None) -> Dict[str, int]:
        """Para el programador (ciclo diario): revisa a cada usuario activo; uno que falle no frena a los demás."""
        total, usuarios = 0, 0
        for usuario_id in self.repo.usuarios_activos():
            try:
                total += self.revisar(usuario_id, hoy)["nuevas"]
                usuarios += 1
            except Exception as error:
                logger.warning("Alertas: falló la revisión del usuario %s: %s", usuario_id, error)
        return {"usuarios": usuarios, "alertas_nuevas": total}

    def listar(self, usuario_id: str, solo_nuevas: bool = False) -> List[dict]:
        return self.repo.listar(usuario_id, solo_nuevas)

    def conteo(self, usuario_id: str) -> Dict[str, int]:
        return {"nuevas": self.repo.contar_nuevas(usuario_id)}

    def marcar_vistas(self, usuario_id: str, ids: List[int]) -> Dict[str, int]:
        return {"marcadas": self.repo.marcar_vistas(usuario_id, ids)}

    def atender(self, usuario_id: str, alerta_id: int) -> Dict[str, Any]:
        if not self.repo.marcar_atendida(usuario_id, alerta_id):
            raise RecursoNoEncontrado("Alerta no encontrada.")
        return {"mensaje": "Alerta atendida."}

    def objetivos(self, usuario_id: str) -> List[dict]:
        return self.repo.objetivos_activos(usuario_id)

    def definir_objetivo(
        self, usuario_id: str, precio_kg: float, producto_id: Optional[int] = None, producto: Optional[str] = None,
    ) -> dict:
        """Por id o por nombre (las tarjetas de Panorama traen el nombre del producto, no su id)."""
        if precio_kg is None or precio_kg <= 0:
            raise DatosInvalidos("El precio objetivo debe ser mayor que cero.")
        if producto_id is None and producto:
            producto_id = self.repo.producto_por_nombre(usuario_id, producto)
        if producto_id is None:
            raise RecursoNoEncontrado("No encontramos ese producto entre los tuyos.")
        return self.repo.guardar_objetivo(usuario_id, producto_id, round(float(precio_kg), 2))

    MARGEN_SUGERIDO = 0.20

    def sugerencia_objetivo(self, usuario_id: str, producto: str) -> Dict[str, Any]:
        """
        Con qué precio objetivo empezar: si alguna siembra de ese producto ya tiene costo por kilo,
        ese costo más 20 % ("para ganar al menos 20 %"). Si no, nada: el campesino elige.
        """
        if self.siembras is None:
            return {"costo_por_unidad": None, "sugerido": None}
        producto_id = self.repo.producto_por_nombre(usuario_id, producto)
        if producto_id is None:
            return {"costo_por_unidad": None, "sugerido": None}
        for siembra in self.siembras.listar(usuario_id, producto_id=producto_id):
            try:
                cuentas = self.siembras.detalle(siembra.id, usuario_id)["como_va"]
            except Exception:
                continue
            costo = cuentas.get("costo_por_unidad")
            if costo and (cuentas.get("unidad") or "").lower() in ("kg", "kilo", "kilos"):
                return {
                    "costo_por_unidad": costo,
                    "sugerido": round(costo * (1 + self.MARGEN_SUGERIDO), -1),
                    "siembra": siembra.nombre,
                }
        return {"costo_por_unidad": None, "sugerido": None}

    def cancelar_objetivo(self, usuario_id: str, objetivo_id: int) -> dict:
        if not self.repo.cancelar_objetivo(usuario_id, objetivo_id):
            raise RecursoNoEncontrado("Ese objetivo ya no está activo.")
        return {"mensaje": "Ya no te avisaremos por ese precio."}
