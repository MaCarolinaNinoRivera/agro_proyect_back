import time
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.geo_entities import Departamento, Municipio, nombre_para_mostrar

SEGUNDOS_EN_CACHE = 60 * 60

_SQL_MUNICIPIOS = text(
    """
    SELECT codigo_divipola, municipio, codigo_departamento, departamento,
           piso_termico, altitud_m, ciudad_sipsa_cercana_id, distancia_ciudad_sipsa_km
    FROM geo.municipios
    ORDER BY departamento_norm, municipio_norm
    """
)

def _a_municipio(fila) -> Municipio:
    return Municipio(
        codigo=fila.codigo_divipola,
        nombre=nombre_para_mostrar(fila.municipio),
        departamento_codigo=fila.codigo_departamento,
        departamento=nombre_para_mostrar(fila.departamento),
        piso_termico=fila.piso_termico,
        altitud_m=fila.altitud_m,
        ciudad_sipsa_cercana_id=fila.ciudad_sipsa_cercana_id,
        distancia_ciudad_sipsa_km=fila.distancia_ciudad_sipsa_km,
    )

class GeoRepository:
    _municipios: Dict[str, Municipio] = {}
    _leido_en: float = 0.0

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def _cargar(self) -> Dict[str, Municipio]:
        cls = type(self)
        if not cls._municipios or time.monotonic() - cls._leido_en > SEGUNDOS_EN_CACHE:
            with self.engine.connect() as conexion:
                filas = conexion.execute(_SQL_MUNICIPIOS).all()
            cls._municipios = {f.codigo_divipola: _a_municipio(f) for f in filas}
            cls._leido_en = time.monotonic()
        return cls._municipios

    def listar_departamentos(self) -> List[Departamento]:
        vistos: Dict[str, Departamento] = {}
        for m in self._cargar().values():
            vistos.setdefault(m.departamento_codigo, Departamento(m.departamento_codigo, m.departamento))
        return list(vistos.values())

    def listar_municipios(self, departamento_codigo: str) -> List[Municipio]:
        return [m for m in self._cargar().values() if m.departamento_codigo == departamento_codigo]

    def obtener_municipio(self, codigo: str) -> Optional[Municipio]:
        return self._cargar().get(codigo)

    @classmethod
    def vaciar_cache(cls) -> None:
        """Para después de volver a correr src.jobs.cargar_municipios sin reiniciar la API."""
        cls._municipios = {}
        cls._leido_en = 0.0
