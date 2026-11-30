from typing import List, Optional, Protocol

from src.domain.geo_entities import Departamento, Municipio

class GeoRepositoryPort(Protocol):
    def listar_departamentos(self) -> List[Departamento]: ...

    def listar_municipios(self, departamento_codigo: str) -> List[Municipio]: ...

    def obtener_municipio(self, codigo: str) -> Optional[Municipio]: ...
