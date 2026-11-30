import subprocess
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from src.adapters.outbound.database.candado_proceso import CandadoProceso
from src.adapters.outbound.database.tareas_clima_repository import TareasClimaRepository
from src.application.tareas_clima import MINUTOS_MAXIMOS_POR_PASO, TIPOS, pasos
from src.core.logger import logger

LINEAS_DE_SALIDA = 6

def ejecutar_paso(modulo_y_args, minutos: int) -> dict:
    inicio = time.monotonic()
    try:
        r = subprocess.run([sys.executable, "-m", *modulo_y_args], capture_output=True, text=True,
                           timeout=minutos * 60)
        salida = (r.stdout + r.stderr).strip().splitlines()
        return {"paso": " ".join(modulo_y_args[1:]) or modulo_y_args[0].split(".")[-1],
                "ok": r.returncode == 0, "segundos": round(time.monotonic() - inicio),
                "salida": salida[-LINEAS_DE_SALIDA:]}
    except subprocess.TimeoutExpired:
        return {"paso": " ".join(modulo_y_args[1:]), "ok": False, "segundos": minutos * 60,
                "salida": [f"Se detuvo: tardó más de {minutos} minutos."]}

def main() -> int:
    repo = TareasClimaRepository()
    candado = CandadoProceso("tareas_clima")
    if not candado.adquirir():
        return 0
    try:
        if repo.marcar_interrumpidas():
            logger.warning("Había tareas de clima interrumpidas: quedaron con error para volver a lanzarlas.")
        while (tarea := repo.tomar_siguiente()) is not None:
            logger.info("Tarea de clima #%s: %s %s → %s", tarea["id"], TIPOS[tarea["tipo"]], tarea["desde"], tarea["hasta"])
            error = None
            for paso in pasos(tarea["tipo"], tarea["desde"], tarea["hasta"], tarea.get("departamentos")):
                resultado = ejecutar_paso(paso, MINUTOS_MAXIMOS_POR_PASO[tarea["tipo"]])
                repo.agregar_paso(tarea["id"], resultado)
                if not resultado["ok"]:
                    error = f"Falló el paso '{resultado['paso']}': " + " | ".join(resultado["salida"][-2:])
                    break
            repo.terminar(tarea["id"], "error" if error else "ok", error)
        return 0
    finally:
        candado.liberar()

if __name__ == "__main__":
    sys.exit(main())
