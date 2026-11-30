import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.precios_mercado_repository import PreciosMercadoRepository
from src.core.logger import logger
from src.core.settings import get_config
from src.jobs.cargar_oni import cargar_oni, ultima_carga_exitosa
from src.jobs.ingesta_sipsa import ejecutar_ingesta
from src.jobs.ingesta_sipsa_semanal import ejecutar_ingesta_semanal
from src.jobs.boletines_semanales import actualizar_boletines, ultima_actualizacion_ok as ultima_boletines
from src.ml.comun import tipos_activos
from src.ml.entrenar import ejecutar_entrenamiento
from src.ml.evaluar import ejecutar_evaluacion
from src.ml.predecir import ejecutar_prediccion
from src.ml.repositorio import RepositorioML

_config = get_config()
HORA = _config.INGESTA_SIPSA_HORA
REINTENTO_MINUTOS = _config.INGESTA_REINTENTO_MINUTOS
DIAS_ENTRE_ENTRENAMIENTOS = _config.ML_DIAS_ENTRE_ENTRENAMIENTOS
MAXIMOS_REINTENTOS = _config.INGESTA_MAXIMOS_REINTENTOS
ZONA = ZoneInfo("America/Bogota")
NOMBRE_CANDADO = "programador"
SEGUNDOS_ENTRE_INTENTOS_CANDADO = 60
SEGUNDOS_ENTRE_VERIFICACIONES = 300
CLIMA_ACTIVO = os.environ.get("CLIMA_ACTIVO", "true").lower() != "false"
MINUTOS_ENTRE_REVISIONES_CLIMA = 30
MINUTOS_MAXIMOS_CLIMA = 45
SEGUNDOS_ENTRE_REVISIONES_TAREAS = 60
_ejecutor_tareas = None
HORA_MI_CLIMA = os.environ.get("HORA_MI_CLIMA", "07:30")
MINUTOS_MAXIMOS_IDEAM = 60

def proxima_ejecucion(ahora: datetime) -> datetime:
    hora, minuto = (int(x) for x in HORA.split(":"))
    objetivo = ahora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    return objetivo if objetivo > ahora else objetivo + timedelta(days=1)

def ejecutar_con_reintentos() -> None:
    en_curso = PreciosMercadoRepository().ingesta_en_curso()
    if en_curso:
        logger.info("Ya hay una recolección en curso (#%s, iniciada a mano). Se omite esta.", en_curso["id"])
        return
    for intento in range(1, MAXIMOS_REINTENTOS + 1):
        try:
            ejecutar_ingesta()
            return
        except Exception:
            if intento < MAXIMOS_REINTENTOS:
                logger.warning("Reintento %s de %s en %s minutos", intento + 1, MAXIMOS_REINTENTOS, REINTENTO_MINUTOS)
                time.sleep(REINTENTO_MINUTOS * 60)
    logger.error("La ingesta de SIPSA falló %s veces. Se intentará mañana.", MAXIMOS_REINTENTOS)

def revisar_oni() -> None:
    """El ONI se publica una vez al mes: se descarga solo si la última carga tiene más de 7 días."""
    try:
        ultima = ultima_carga_exitosa()
        if ultima is None or datetime.now(ZONA) - ultima > timedelta(days=7):
            cargar_oni()
    except Exception as exc:
        logger.warning("No se pudo revisar el ONI: %s", exc)

def recolectar_semanal() -> None:
    """Precios semanales por central (351 productos). El servicio solo guarda un año: no se puede saltar."""
    try:
        ejecutar_ingesta_semanal()
    except Exception as exc:
        logger.warning("Recolección semanal de SIPSA falló: %s", exc)
    try:
        ultima = ultima_boletines()
        if ultima is None or datetime.now(ZONA) - ultima > timedelta(days=7):
            actualizar_boletines()
    except Exception as exc:
        logger.warning("Actualización de boletines semanales falló: %s", exc)

def ciclo_ml() -> None:
    """
    Después de los precios del día, para cada tipo de modelo activo (variable ML_TIPOS):
    evaluar lo que ya se puede comparar, reentrenar si toca (una vez al mes) y pronosticar.
    Un fallo de un modelo nunca detiene al otro ni la recolección de precios.
    """
    for tipo in tipos_activos():
        try:
            ejecutar_evaluacion(tipo=tipo)
        except Exception as exc:
            logger.warning("[%s] Evaluación falló: %s", tipo, exc)
        try:
            ultima = RepositorioML().ultima_ejecucion_ok("ENTRENAMIENTO", tipo)
            if ultima is None or datetime.now(ZONA) - ultima > timedelta(days=DIAS_ENTRE_ENTRENAMIENTOS):
                ejecutar_entrenamiento(tipo=tipo)
        except Exception as exc:
            logger.warning("[%s] Entrenamiento falló: %s", tipo, exc)
        try:
            ejecutar_prediccion(tipo=tipo)
        except Exception as exc:
            logger.warning("[%s] Predicción falló: %s", tipo, exc)

MINUTOS_MAXIMOS_ALERTAS = 30

def revisar_alertas() -> None:
    """
    Al final del ciclo, con los precios y pronósticos del día ya cargados: revisa las reglas de
    alertas de cada campesino activo y le crea las suyas. Cada uno ve solo las propias en su
    campana; el resumen queda solo en este registro.

    Corre en un PROCESO APARTE (src/jobs/revisar_alertas.py): así las librerías de los modelos
    no se mezclan con las de la API (en macOS, dos copias de OpenMP detienen el programa).
    Si falla, no afecta lo demás: la app vuelve a revisar cuando el campesino la abre.
    """
    try:
        resultado = subprocess.run(
            [sys.executable, "-m", "src.jobs.revisar_alertas"],
            timeout=MINUTOS_MAXIMOS_ALERTAS * 60,
        )
        if resultado.returncode != 0:
            logger.warning("La revisión de alertas terminó con código %s.", resultado.returncode)
    except subprocess.TimeoutExpired:
        logger.warning("La revisión de alertas tardó más de %s minutos y se detuvo.", MINUTOS_MAXIMOS_ALERTAS)
    except Exception as exc:
        logger.warning("No se pudo lanzar la revisión de alertas: %s", exc)

def revisar_pronostico() -> None:
    """
    Pronóstico del tiempo en un PROCESO APARTE (src/jobs/pronostico_clima.py), como las alertas:
    los archivos GRIB ocupan memoria que se libera al terminar, y un fallo no detiene lo demás.
    Si una corrida no llega, el propio job abre una alarma para el panel de admin.
    """
    if not CLIMA_ACTIVO:
        return
    try:
        resultado = subprocess.run(
            [sys.executable, "-m", "src.jobs.pronostico_clima", "revisar"],
            timeout=MINUTOS_MAXIMOS_CLIMA * 60,
        )
        if resultado.returncode != 0:
            logger.warning("La revisión del pronóstico terminó con código %s.", resultado.returncode)
    except subprocess.TimeoutExpired:
        logger.warning("La revisión del pronóstico tardó más de %s minutos y se detuvo.", MINUTOS_MAXIMOS_CLIMA)
    except Exception as exc:
        logger.warning("No se pudo lanzar la revisión del pronóstico: %s", exc)

def actualizar_mi_clima() -> None:
    """IDEAM (proceso aparte, con su propio candado) y luego el resumen de Mi clima."""
    if not CLIMA_ACTIVO:
        return
    for modulo, args, minutos in (("src.jobs.observaciones_ideam", ["todo"], MINUTOS_MAXIMOS_IDEAM),
                                  ("src.jobs.mi_clima", [], 15)):
        try:
            resultado = subprocess.run([sys.executable, "-m", modulo, *args], timeout=minutos * 60)
            if resultado.returncode != 0:
                logger.warning("%s terminó con código %s.", modulo, resultado.returncode)
        except subprocess.TimeoutExpired:
            logger.warning("%s tardó más de %s minutos y se detuvo.", modulo, minutos)
        except Exception as exc:
            logger.warning("No se pudo lanzar %s: %s", modulo, exc)

def lanzar_tareas_clima() -> None:
    """Si hay tareas en cola y no hay un ejecutor trabajando, lanza uno sin esperarlo."""
    global _ejecutor_tareas
    if _ejecutor_tareas is not None and _ejecutor_tareas.poll() is None:
        return
    try:
        from src.adapters.outbound.database.tareas_clima_repository import TareasClimaRepository
        if TareasClimaRepository().hay_pendientes():
            _ejecutor_tareas = subprocess.Popen([sys.executable, "-m", "src.jobs.tareas_clima"])
            logger.info("Hay tareas de clima en cola: se lanzó el ejecutor (proceso %s).", _ejecutor_tareas.pid)
    except Exception as exc:
        logger.warning("No se pudieron revisar las tareas de clima: %s", exc)

def proxima_a_la_hora(ahora: datetime, hora_texto: str) -> datetime:
    hora, minuto = (int(x) for x in hora_texto.split(":"))
    objetivo = ahora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    return objetivo if objetivo > ahora else objetivo + timedelta(days=1)

def proxima_revision_clima(ahora: datetime) -> datetime:
    """Siguiente :00 o :30."""
    base = ahora.replace(second=0, microsecond=0)
    minutos = MINUTOS_ENTRE_REVISIONES_CLIMA - base.minute % MINUTOS_ENTRE_REVISIONES_CLIMA
    return base + timedelta(minutes=minutos)

def ciclo_completo() -> None:
    ejecutar_con_reintentos()
    revisar_oni()
    recolectar_semanal()
    ciclo_ml()
    revisar_alertas()

def ponerse_al_dia() -> None:
    """Al tomar el turno: recupera lo que no se haya hecho (p. ej., el contenedor estuvo apagado)."""
    ultima = PreciosMercadoRepository().ultima_ingesta_exitosa()
    if ultima is None or datetime.now(ZONA) - ultima > timedelta(hours=20):
        logger.info("Última recolección exitosa: %s. Se ejecuta ahora.", ultima)
        ejecutar_con_reintentos()
    revisar_oni()
    recolectar_semanal()
    ciclo_ml()
    revisar_alertas()
    revisar_pronostico()

def esperar_turno(candado: CandadoProceso) -> None:
    """Bloquea hasta que este proceso tenga el candado. Las réplicas de más se quedan aquí."""
    avisado = False
    while not candado.adquirir():
        if not avisado:
            logger.info(
                "Otra copia del programador está trabajando. Esta queda en espera y "
                "reintenta cada %s s (tomará el turno si la otra se detiene).",
                SEGUNDOS_ENTRE_INTENTOS_CANDADO,
            )
            avisado = True
        time.sleep(SEGUNDOS_ENTRE_INTENTOS_CANDADO)

def dormir_hasta(objetivo: datetime, candado: CandadoProceso) -> bool:
    """
    Duerme hasta `objetivo` en tramos cortos y confirma en cada tramo que conserva el candado.
    Devuelve False si lo perdió (por ejemplo, se cortó la conexión con la base).
    """
    while True:
        restante = (objetivo - datetime.now(ZONA)).total_seconds()
        if restante <= 0:
            return True
        time.sleep(max(1, min(restante, SEGUNDOS_ENTRE_VERIFICACIONES)))
        if not candado.sigue_vigente():
            logger.error("El programador perdió el candado mientras esperaba el siguiente ciclo.")
            return False

def trabajar(candado: CandadoProceso, ponerse_al_dia_primero: bool) -> None:
    """
    Dos tareas mientras este proceso tenga el candado: el ciclo diario de SIPSA a la HORA
    configurada y la revisión del pronóstico cada 30 min. Regresa solo si pierde el candado.
    """
    if ponerse_al_dia_primero:
        ponerse_al_dia()
    siguiente_sipsa = proxima_ejecucion(datetime.now(ZONA))
    siguiente_clima = proxima_revision_clima(datetime.now(ZONA))
    siguiente_mi_clima = proxima_a_la_hora(datetime.now(ZONA), HORA_MI_CLIMA)
    siguiente_tareas = datetime.now(ZONA)
    logger.info("Próxima recolección de SIPSA: %s", siguiente_sipsa.isoformat())
    while True:
        objetivo = (min(siguiente_sipsa, siguiente_clima, siguiente_mi_clima, siguiente_tareas)
                    if CLIMA_ACTIVO else siguiente_sipsa)
        if not dormir_hasta(objetivo, candado):
            return
        ahora = datetime.now(ZONA)
        if ahora >= siguiente_sipsa:
            ciclo_completo()
            siguiente_sipsa = proxima_ejecucion(datetime.now(ZONA))
            logger.info("Próxima recolección de SIPSA: %s", siguiente_sipsa.isoformat())
        if CLIMA_ACTIVO and ahora >= siguiente_clima:
            revisar_pronostico()
            siguiente_clima = proxima_revision_clima(datetime.now(ZONA))
        if CLIMA_ACTIVO and ahora >= siguiente_mi_clima:
            actualizar_mi_clima()
            siguiente_mi_clima = proxima_a_la_hora(datetime.now(ZONA), HORA_MI_CLIMA)
        if CLIMA_ACTIVO and ahora >= siguiente_tareas:
            lanzar_tareas_clima()
            siguiente_tareas = datetime.now(ZONA) + timedelta(seconds=SEGUNDOS_ENTRE_REVISIONES_TAREAS)

def main() -> None:
    parser = argparse.ArgumentParser(description="Programador de recolección de precios, modelos, alertas y clima.")
    parser.add_argument("--una-vez", action="store_true",
                        help="Corre el ciclo completo una sola vez y termina (útil en local).")
    args = parser.parse_args()

    candado = CandadoProceso(NOMBRE_CANDADO)

    if args.una_vez:
        if not candado.adquirir():
            logger.warning("Otra copia del programador está trabajando. No se corre el ciclo para no duplicarlo.")
            sys.exit(1)
        with candado:
            logger.info("Programador: ciclo completo, una sola vez.")
            ciclo_completo()
            revisar_pronostico()
            actualizar_mi_clima()
        logger.info("Listo. Programador terminado.")
        return

    logger.info("Programador iniciado. Recolección de SIPSA diaria a las %s (hora de Colombia).", HORA)

    ya_trabajo = False
    while True:
        esperar_turno(candado)
        trabajar(candado, ponerse_al_dia_primero=not ya_trabajo)
        ya_trabajo = True
        candado.liberar()
        logger.warning("Se perdió el turno. El programador intentará retomarlo.")

if __name__ == "__main__":
    main()
