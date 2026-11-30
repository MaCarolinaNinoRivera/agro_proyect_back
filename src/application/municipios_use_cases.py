from __future__ import annotations

import csv
import io
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from src.application.errors import DatosInvalidos, RecursoNoEncontrado
from src.domain.geo_entities import normalizar
from src.ports.outbound.elevacion_port import ElevacionPort
from src.ports.outbound.geo_admin_repository_port import GeoAdminRepositoryPort

FILAS_ESPERADAS = 1122
TAMANO_MAXIMO_CSV = 2 * 1024 * 1024
KM_LEJANO = 150

_ENCABEZADOS = {
    "codigo_departamento": ("CODIGO DEPARTAMENTO",),
    "departamento": ("NOMBRE DEPARTAMENTO",),
    "codigo_divipola": ("CODIGO MUNICIPIO",),
    "municipio": ("NOMBRE MUNICIPIO",),
    "tipo": ("TIPO",),
    "longitud": ("LONGITUD",),
    "latitud": ("LATITUD",),
}
_TIPOS = {"MUNICIPIO": "Municipio", "ISLA": "Isla", "AREA NO MUNICIPALIZADA": "Área no municipalizada"}

ALIAS_DEPARTAMENTO = {
    "BOGOTA": "BOGOTA D C",
    "BOGOTA DC": "BOGOTA D C",
    "VALLE": "VALLE DEL CAUCA",
    "GUAJIRA": "LA GUAJIRA",
    "NORTE SANTANDER": "NORTE DE SANTANDER",
    "SAN ANDRES": "ARCHIPIELAGO DE SAN ANDRES PROVIDENCIA Y SANTA CATALINA",
    "SAN ANDRES Y PROVIDENCIA": "ARCHIPIELAGO DE SAN ANDRES PROVIDENCIA Y SANTA CATALINA",
}

ALIAS_MUNICIPIO = {
    "BOGOTA": "11001", "BOGOTA D C": "11001", "SANTAFE DE BOGOTA": "11001",
    "CUCUTA": "54001", "CARTAGENA": "13001", "CALI": "76001", "TUMACO": "52835",
    "BUGA": "76111",
}

ALTITUDES_DE_CONTROL = {
    "15001": ("Tunja", 2650, 2950),
    "11001": ("Bogotá", 2500, 2700),
    "13001": ("Cartagena", -10, 120),
}

@dataclass
class LecturaCsv:
    filas: List[Dict[str, Any]]
    advertencias: List[str] = field(default_factory=list)

def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia en línea recta sobre la Tierra (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))

def _a_numero(valor: str) -> float:
    return float(valor.strip().replace(",", "."))

def leer_csv_divipola(contenido: bytes) -> LecturaCsv:
    """
    Valida y convierte el CSV del DIVIPOLA. Tolera lo que suele pasar cuando alguien
    abre y guarda el archivo en Excel: separador ';', codificación Windows y ceros
    iniciales perdidos ('5001' en lugar de '05001'). Si algo no se puede arreglar, lo rechaza
    con la lista de errores, sin tocar la base.
    """
    if len(contenido) > TAMANO_MAXIMO_CSV:
        raise DatosInvalidos("El archivo es demasiado grande para ser el DIVIPOLA (máximo 2 MB).")
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = contenido.decode("cp1252")

    primera_linea = texto.split("\n", 1)[0]
    separador = ";" if primera_linea.count(";") > primera_linea.count(",") else ","
    lector = csv.reader(io.StringIO(texto), delimiter=separador)
    try:
        encabezados = [normalizar(h) for h in next(lector)]
    except StopIteration:
        raise DatosInvalidos("El archivo está vacío.")

    posiciones: Dict[str, int] = {}
    for campo, prefijos in _ENCABEZADOS.items():
        for i, h in enumerate(encabezados):
            if any(h.startswith(p) for p in prefijos):
                posiciones[campo] = i
                break
    faltantes = [campo for campo in _ENCABEZADOS if campo not in posiciones]
    if faltantes:
        raise DatosInvalidos(
            "El archivo no parece el DIVIPOLA del DANE: faltan las columnas "
            + ", ".join(faltantes) + "."
        )

    filas, errores, vistos = [], [], set()
    ceros_completados = 0
    for numero, crudo in enumerate(lector, start=2):
        if not any(c.strip() for c in crudo):
            continue
        valor = lambda campo: (crudo[posiciones[campo]] if posiciones[campo] < len(crudo) else "").strip()

        cod_dep, cod_mun = valor("codigo_departamento"), valor("codigo_divipola")
        if cod_dep.isdigit() and len(cod_dep) < 2 or cod_mun.isdigit() and len(cod_mun) < 5:
            ceros_completados += 1
        cod_dep, cod_mun = cod_dep.zfill(2), cod_mun.zfill(5)
        if not re.fullmatch(r"\d{2}", cod_dep) or not re.fullmatch(r"\d{5}", cod_mun):
            errores.append(f"Línea {numero}: código inválido ({cod_dep} / {cod_mun}).")
            continue
        if not cod_mun.startswith(cod_dep):
            errores.append(f"Línea {numero}: el municipio {cod_mun} no pertenece al departamento {cod_dep}.")
            continue
        if cod_mun in vistos:
            errores.append(f"Línea {numero}: el código {cod_mun} está repetido.")
            continue
        try:
            lat, lon = _a_numero(valor("latitud")), _a_numero(valor("longitud"))
        except ValueError:
            errores.append(f"Línea {numero} ({cod_mun}): coordenadas no numéricas.")
            continue
        if not (-5 <= lat <= 14 and -82 <= lon <= -66):
            errores.append(f"Línea {numero} ({cod_mun}): coordenadas fuera de Colombia.")
            continue
        tipo = _TIPOS.get(normalizar(valor("tipo")))
        if tipo is None:
            errores.append(f"Línea {numero} ({cod_mun}): tipo desconocido '{valor('tipo')}'.")
            continue

        vistos.add(cod_mun)
        filas.append({
            "codigo_divipola": cod_mun,
            "codigo_departamento": cod_dep,
            "departamento": valor("departamento"),
            "departamento_norm": normalizar(valor("departamento")),
            "municipio": valor("municipio"),
            "municipio_norm": normalizar(valor("municipio")),
            "tipo": tipo,
            "latitud": lat,
            "longitud": lon,
        })

    if errores:
        muestra = errores[:15]
        resto = f" (y {len(errores) - 15} errores más)" if len(errores) > 15 else ""
        raise DatosInvalidos("El archivo tiene errores y no se cargó nada: " + " ".join(muestra) + resto)
    if not filas:
        raise DatosInvalidos("El archivo no tiene filas de municipios.")

    advertencias = []
    if ceros_completados:
        advertencias.append(
            f"A {ceros_completados} filas les faltaba el cero inicial del código (pasa al abrir el "
            "archivo en Excel). Se completó automáticamente."
        )
    if len(filas) != FILAS_ESPERADAS:
        advertencias.append(
            f"El archivo tiene {len(filas)} municipios y se esperaban {FILAS_ESPERADAS}. "
            "Revisa si el DANE cambió el DIVIPOLA o si el archivo está incompleto."
        )
    return LecturaCsv(filas, advertencias)

class CargaMunicipiosUseCase:
    def __init__(self, repo: GeoAdminRepositoryPort, elevacion: Optional[ElevacionPort] = None):
        self.repo = repo
        self.elevacion = elevacion

    def ejecutar(
        self,
        carga_id: Optional[int] = None,
        filas: Optional[List[Dict[str, Any]]] = None,
        advertencias: Optional[List[str]] = None,
        recalcular_altitud: bool = False,
        al_avanzar: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Corre los pasos en orden. Con filas, empieza por guardar el CSV; sin filas, es un recálculo.
        Si un paso falla, se detiene y el resumen conserva lo que alcanzó a hacer.
        """
        resumen: Dict[str, Any] = {"advertencias": list(advertencias or [])}

        def avanzar(paso: str, datos: Dict[str, Any]) -> None:
            resumen[paso] = datos
            resumen["advertencias"].extend(datos.pop("_advertencias", []))
            if carga_id is not None:
                self.repo.actualizar_carga(carga_id, resumen)
            if al_avanzar:
                al_avanzar({paso: datos})

        try:
            if filas is not None:
                avanzar("carga", self.guardar_municipios(filas))
            avanzar("altitud", self.calcular_altitud(todos=recalcular_altitud))
            avanzar("cruce", self.cruzar_ciudades())
            avanzar("cercanas", self.calcular_cercanas())
            avanzar("usuarios", self.asignar_usuarios())
        except Exception as exc:
            if carga_id is not None:
                self.repo.actualizar_carga(carga_id, resumen, estado="error", error=str(exc))
            raise

        estado = "con_avisos" if resumen["advertencias"] else "ok"
        if carga_id is not None:
            self.repo.actualizar_carga(carga_id, resumen, estado=estado)
        resumen["estado"] = estado
        return resumen

    def guardar_municipios(self, filas: List[Dict[str, Any]]) -> Dict[str, Any]:
        resultado = self.repo.guardar_municipios(filas)
        if resultado["sobrantes"]:
            resultado["_advertencias"] = [
                f"Hay {len(resultado['sobrantes'])} municipios en la base que ya no están en el archivo: "
                + ", ".join(resultado["sobrantes"][:10])
            ]
        return resultado

    def calcular_altitud(self, todos: bool = False) -> Dict[str, Any]:
        pendientes = self.repo.municipios_para_altitud(todos)
        if not pendientes:
            return {"actualizados": 0, "sin_dato": [], "controles": self._controles()}
        if self.elevacion is None:
            raise RuntimeError("No hay servicio de elevación configurado.")

        altitudes, sin_dato = self.elevacion.altitudes(pendientes)
        if not altitudes and len(sin_dato) > 10:
            raise RuntimeError(
                f"No se obtuvo ninguna altitud ({len(sin_dato)} municipios). "
                "Revisa la salida a internet hacia el Copernicus DEM."
            )
        self.repo.guardar_altitudes(altitudes, self.elevacion.fuente)

        resultado: Dict[str, Any] = {
            "actualizados": len(altitudes), "sin_dato": sin_dato, "controles": self._controles(),
        }
        avisos = []
        if sin_dato:
            avisos.append(f"{len(sin_dato)} municipios quedaron sin altitud: {', '.join(sin_dato[:10])}.")
        avisos += [f"Control de altitud: {c['municipio']} quedó con {c['altitud_m']} m, fuera de lo esperado."
                   for c in resultado["controles"] if not c["ok"]]
        resultado["_advertencias"] = avisos
        return resultado

    def _controles(self) -> List[Dict[str, Any]]:
        actuales = self.repo.altitudes(list(ALTITUDES_DE_CONTROL))
        return [
            {"municipio": nombre, "altitud_m": actuales.get(codigo),
             "ok": actuales.get(codigo) is not None and minimo <= actuales[codigo] <= maximo}
            for codigo, (nombre, minimo, maximo) in ALTITUDES_DE_CONTROL.items()
        ]

    def cruzar_ciudades(self) -> Dict[str, Any]:
        detalle = self.estado_cruce()
        aplicables = [(c["ciudad_sipsa_id"], c["codigo_divipola"]) for c in detalle
                      if c["metodo"] in ("equivalencia_manual", "alias", "departamento_y_nombre")]
        self.repo.enlazar_ciudades(aplicables)
        pendientes = [c for c in detalle if c["metodo"] in ("solo_nombre_sugerido", "sin_cruce")]
        resultado: Dict[str, Any] = {
            "total": len(detalle), "enlazadas": len(aplicables), "pendientes": len(pendientes),
        }
        if pendientes:
            resultado["_advertencias"] = [
                f"{len(pendientes)} ciudades SIPSA necesitan revisión: "
                + ", ".join(f"{c['municipio']} ({c['departamento']})" for c in pendientes[:10])
                + ". Corrígelas en Ciudades SIPSA del panel de admin."
            ]
        return resultado

    def estado_cruce(self) -> List[Dict[str, Any]]:
        """Para cada ciudad SIPSA: a qué municipio corresponde y cómo se decidió."""
        municipios = self.repo.municipios_para_cruce()
        if not municipios:
            raise RuntimeError("geo.municipios está vacía: primero carga el DIVIPOLA.")
        validos = {m[0] for m in municipios}
        por_dep_y_nombre = {(m[1], m[2]): m[0] for m in municipios}
        por_nombre: Dict[str, List[str]] = defaultdict(list)
        for codigo, _, nombre in municipios:
            por_nombre[nombre].append(codigo)
        manuales = self.repo.equivalencias()

        detalle = []
        for c in self.repo.ciudades_sipsa():
            dep = normalizar(c["departamento"])
            dep = ALIAS_DEPARTAMENTO.get(dep, dep)
            mun = normalizar(c["municipio"])
            codigo, metodo, nota = None, "sin_cruce", ""

            if c["id"] in manuales and manuales[c["id"]] in validos:
                codigo, metodo = manuales[c["id"]], "equivalencia_manual"
            elif mun in ALIAS_MUNICIPIO:
                codigo, metodo = ALIAS_MUNICIPIO[mun], "alias"
            elif (dep, mun) in por_dep_y_nombre:
                codigo, metodo = por_dep_y_nombre[(dep, mun)], "departamento_y_nombre"
            elif len(por_nombre.get(mun, [])) == 1:
                codigo, metodo = por_nombre[mun][0], "solo_nombre_sugerido"
                nota = "El departamento no coincide; confirma si es este municipio."
            else:
                opciones = por_nombre.get(mun, [])
                nota = (f"El nombre existe en {len(opciones)} departamentos: {', '.join(opciones)}."
                        if opciones else "No se encontró un municipio con ese nombre.")

            detalle.append({
                "ciudad_sipsa_id": c["id"], "departamento": c["departamento"], "municipio": c["municipio"],
                "activo": c["activo"], "codigo_divipola": codigo, "metodo": metodo, "nota": nota,
                "enlazada_a": c["municipio_codigo"],
            })
        return detalle

    def calcular_cercanas(self) -> Dict[str, Any]:
        ciudades = [c for c in self.repo.ciudades_sipsa()
                    if c["activo"] and c["municipio_codigo"] and c["latitud"] is not None]
        if not ciudades:
            raise RuntimeError("No hay ciudades SIPSA activas enlazadas a un municipio.")
        cercanas = []
        for codigo, lat, lon in self.repo.coordenadas_municipios():
            km, ciudad_id = min(
                (distancia_km(lat, lon, float(c["latitud"]), float(c["longitud"])), c["id"]) for c in ciudades
            )
            cercanas.append((codigo, ciudad_id, round(km, 1)))
        self.repo.guardar_cercanas(cercanas)
        lejanos = sum(1 for _, _, km in cercanas if km > KM_LEJANO)
        return {"municipios": len(cercanas), "ciudades_activas": len(ciudades), f"a_mas_de_{KM_LEJANO}_km": lejanos}

    def asignar_usuarios(self) -> Dict[str, Any]:
        asignados, sin_municipio = self.repo.asignar_municipio_inicial_a_usuarios()
        return {"asignados": asignados, "sin_municipio": sin_municipio}

    def asignar_municipio_a_ciudad(self, ciudad_id: int, codigo: str, usuario_id: Optional[str],
                                   nota: Optional[str] = None) -> Dict[str, Any]:
        """Corrige una ciudad SIPSA a mano y deja todo lo que depende de ella al día."""
        if not any(c["id"] == ciudad_id for c in self.repo.ciudades_sipsa()):
            raise RecursoNoEncontrado("La ciudad SIPSA no existe.")
        if codigo not in {m[0] for m in self.repo.municipios_para_cruce()}:
            raise DatosInvalidos(f"El municipio {codigo} no existe en el DIVIPOLA.")
        self.repo.guardar_equivalencia(ciudad_id, codigo, usuario_id, nota)
        self.repo.enlazar_ciudades([(ciudad_id, codigo)])
        return {"cercanas": self.calcular_cercanas(), "usuarios": self.asignar_usuarios()}
