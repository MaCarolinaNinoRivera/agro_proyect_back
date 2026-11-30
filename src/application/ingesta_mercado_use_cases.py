import threading
from typing import Any, Callable, Dict, List, Optional

from src.application.errors import Conflicto, DatosInvalidos
from src.core.logger import logger
from src.core.settings import get_config

_config = get_config()
MAXIMO_ARCHIVOS = int(getattr(_config, "MAXIMO_ARCHIVOS", 15))
MAXIMO_BYTES_POR_ARCHIVO = getattr(_config, "MAXIMO_BYTES_POR_ARCHIVO", 26214400)

_lock_ingesta = threading.Lock()
_lock_boletines = threading.Lock()
_lock_semanal = threading.Lock()
_estado_boletines: Dict[str, Any] = {"estado": "SIN_EJECUTAR"}

class IngestaMercadoUseCases:
    def __init__(
        self,
        repositorio,
        ejecutar_ingesta: Callable[..., dict],
        cargar_mensual: Optional[Callable[[str, bytes], dict]] = None,
        resumen_mensual: Optional[Callable[[], list]] = None,
        cargar_abastecimiento: Optional[Callable[[str, bytes], dict]] = None,
        resumen_abastecimiento: Optional[Callable[[], dict]] = None,
        actualizar_boletines: Optional[Callable[..., dict]] = None,
        cargar_boletines: Optional[Callable[[list], list]] = None,
        resumen_boletines: Optional[Callable[[], dict]] = None,
        ingesta_semanal: Optional[Callable[[], dict]] = None,
    ):
        self.repositorio = repositorio
        self._ejecutar_ingesta = ejecutar_ingesta
        self._cargar_mensual = cargar_mensual
        self._resumen_mensual = resumen_mensual
        self._cargar_abastecimiento = cargar_abastecimiento
        self._resumen_abastecimiento = resumen_abastecimiento
        self._actualizar_boletines = actualizar_boletines
        self._cargar_boletines = cargar_boletines
        self._resumen_boletines = resumen_boletines
        self._ingesta_semanal = ingesta_semanal

    def iniciar_ingesta_sipsa(self) -> Dict[str, Any]:
        """
        Inicia la recolección de SIPSA en segundo plano y responde de inmediato.
        Tarda lo que tarde el DANE (~35 s); su avance se consulta con listar_ingestas.
        """
        if not _lock_ingesta.acquire(blocking=False):
            raise Conflicto("Ya hay una recolección de precios en curso. Espera a que termine.")
        try:
            en_curso = self.repositorio.ingesta_en_curso()
            if en_curso:
                raise Conflicto(
                    f"Ya hay una recolección en curso (#{en_curso['id']}). Espera a que termine."
                )
            ingesta_id = self.repositorio.iniciar_ingesta()
        except Exception:
            _lock_ingesta.release()
            raise

        def _tarea():
            try:
                self._ejecutar_ingesta(repositorio=self.repositorio, ingesta_id=ingesta_id)
            except Exception as exc:
                logger.warning("Recolección manual #%s terminó con error: %s", ingesta_id, exc)
            finally:
                _lock_ingesta.release()

        threading.Thread(target=_tarea, name=f"ingesta-sipsa-{ingesta_id}", daemon=True).start()
        logger.info("Recolección manual de SIPSA iniciada: #%s", ingesta_id)
        return {
            "mensaje": "Recolección iniciada. Tarda alrededor de un minuto; consulta su estado en las ingestas.",
            "ingesta_id": ingesta_id,
            "estado": "EN_CURSO",
        }

    def listar_ingestas(self, limite: int = 20) -> List[Dict[str, Any]]:
        if not 1 <= limite <= 100:
            raise DatosInvalidos("El límite debe estar entre 1 y 100.")
        return self.repositorio.listar_ingestas(limite)

    def obtener_ingesta(self, ingesta_id: int) -> Optional[Dict[str, Any]]:
        return next((i for i in self.repositorio.listar_ingestas(100) if i["id"] == ingesta_id), None)

    def resumen_precios(self) -> Dict[str, Any]:
        return self.repositorio.resumen_precios()

    def cargar_precios_mensuales(self, archivos: List[tuple]) -> Dict[str, Any]:
        """
        Carga uno o varios CSV mensuales de SIPSA-P (datos.gov.co).
        "archivos": [(nombre, contenido_en_bytes), ...]. Cada archivo se carga por separado:
        si uno falla, los demás siguen, y la respuesta dice qué pasó con cada uno.
        """
        if not archivos:
            raise DatosInvalidos("Envía al menos un archivo CSV.")
        if len(archivos) > MAXIMO_ARCHIVOS:
            raise DatosInvalidos(f"Puedes enviar hasta {MAXIMO_ARCHIVOS} archivos a la vez.")

        resultados = []
        for nombre, contenido in archivos:
            nombre = (nombre or "archivo.csv").replace("\\", "/").split("/")[-1][:200]
            if not nombre.lower().endswith(".csv"):
                resultados.append({"archivo": nombre, "estado": "ERROR", "error": "Solo se aceptan archivos .csv."})
            elif len(contenido) > MAXIMO_BYTES_POR_ARCHIVO:
                resultados.append({"archivo": nombre, "estado": "ERROR",
                                   "error": f"El archivo supera {MAXIMO_BYTES_POR_ARCHIVO // (1024 * 1024)} MB."})
            elif not contenido:
                resultados.append({"archivo": nombre, "estado": "ERROR", "error": "El archivo está vacío."})
            else:
                resultados.append(self._cargar_mensual(nombre, contenido))

        correctos = [r for r in resultados if r["estado"] == "OK"]
        return {
            "mensaje": f"{len(correctos)} de {len(resultados)} archivos cargados.",
            "archivos_cargados": len(correctos),
            "archivos_con_error": len(resultados) - len(correctos),
            "precios_nuevos": sum(r.get("insertados", 0) for r in correctos),
            "precios_actualizados": sum(r.get("actualizados", 0) for r in correctos),
            "resultados": resultados,
        }

    def resumen_precios_mensuales(self) -> List[Dict[str, Any]]:
        return self._resumen_mensual()

    def cargar_series_abastecimiento(self, nombre: str, contenido: bytes) -> Dict[str, Any]:
        """Carga el Excel "Series históricas componente abastecimiento" del DANE."""
        nombre = (nombre or "archivo.xlsx").replace("\\", "/").split("/")[-1][:200]
        if not nombre.lower().endswith(".xlsx"):
            raise DatosInvalidos("Envía el archivo Excel (.xlsx) de series históricas de abastecimiento.")
        if not contenido:
            raise DatosInvalidos("El archivo está vacío.")
        if len(contenido) > MAXIMO_BYTES_POR_ARCHIVO:
            raise DatosInvalidos(f"El archivo supera {MAXIMO_BYTES_POR_ARCHIVO // (1024 * 1024)} MB.")
        return self._cargar_abastecimiento(nombre, contenido)

    def resumen_series_abastecimiento(self) -> Dict[str, Any]:
        return self._resumen_abastecimiento()

    def iniciar_actualizacion_boletines(self, desde: Optional[int], hasta: Optional[int]) -> Dict[str, Any]:
        """
        Descarga y carga los boletines semanales del DANE de esos años, en segundo plano.
        Salta los que ya están en la base. Un año nuevo tarda segundos; todos (2016 en adelante),
        cerca de una hora la primera vez.
        """
        from datetime import date, datetime
        anio = date.today().year
        desde, hasta = desde or anio, hasta or anio
        if not (2012 <= desde <= hasta <= anio):
            raise DatosInvalidos(f"Los años deben estar entre 2012 y {anio}, con 'desde' menor o igual que 'hasta'.")
        if not _lock_boletines.acquire(blocking=False):
            raise Conflicto("Ya hay una actualización de boletines en curso. Consulta su estado.")
        _estado_boletines.clear()
        _estado_boletines.update(estado="EN_CURSO", desde=desde, hasta=hasta, iniciada_en=datetime.now().isoformat())

        def _tarea():
            try:
                resultado = self._actualizar_boletines(desde, hasta)
                _estado_boletines.update(estado=resultado.get("estado", "OK"), resultado=resultado)
            except Exception as exc:
                _estado_boletines.update(estado="ERROR", error=str(exc)[:500])
            finally:
                _estado_boletines["terminada_en"] = datetime.now().isoformat()
                _lock_boletines.release()

        threading.Thread(target=_tarea, name="boletines-semanales", daemon=True).start()
        return {"mensaje": f"Actualización de boletines {desde}–{hasta} iniciada. Consulta su estado.", **_estado_boletines}

    def estado_actualizacion_boletines(self) -> Dict[str, Any]:
        return dict(_estado_boletines)

    def cargar_boletines(self, archivos: List[tuple]) -> Dict[str, Any]:
        """Anexos subidos a mano (.xls o .xlsx). Las fechas salen del título o del nombre del archivo."""
        if not archivos:
            raise DatosInvalidos("Envía al menos un anexo del boletín semanal.")
        if len(archivos) > 60:
            raise DatosInvalidos("Puedes enviar hasta 60 anexos a la vez.")
        validos, resultados = [], []
        for nombre, contenido in archivos:
            nombre = (nombre or "anexo.xlsx").replace("\\", "/").split("/")[-1][:200]
            if not nombre.lower().endswith((".xls", ".xlsx")):
                resultados.append({"archivo": nombre, "estado": "ERROR", "error": "Solo se aceptan archivos .xls o .xlsx."})
            elif not contenido or len(contenido) > MAXIMO_BYTES_POR_ARCHIVO:
                resultados.append({"archivo": nombre, "estado": "ERROR", "error": "Archivo vacío o de más de 25 MB."})
            else:
                validos.append((nombre, contenido))
        resultados += self._cargar_boletines(validos) if validos else []
        ok = [r for r in resultados if r["estado"] == "OK"]
        return {"mensaje": f"{len(ok)} de {len(resultados)} anexos cargados.",
                "precios_nuevos": sum(r.get("insertados", 0) for r in ok), "resultados": resultados}

    def resumen_boletines(self) -> Dict[str, Any]:
        return self._resumen_boletines()

    def iniciar_ingesta_semanal(self) -> Dict[str, Any]:
        """Recolecta ya la operación semanal del servicio del DANE (~30 s), en segundo plano."""
        if not _lock_semanal.acquire(blocking=False):
            raise Conflicto("Ya hay una recolección semanal en curso. Espera a que termine.")

        def _tarea():
            try:
                self._ingesta_semanal()
            except Exception as exc:
                logger.warning("Recolección semanal manual falló: %s", exc)
            finally:
                _lock_semanal.release()

        threading.Thread(target=_tarea, name="sipsa-semanal", daemon=True).start()
        return {"estado": "EN_CURSO", "mensaje": "Recolección semanal iniciada. Su resultado aparecerá en las ingestas "
                                                 "con la fuente 'SIPSA-P semanal (SOAP)'."}
