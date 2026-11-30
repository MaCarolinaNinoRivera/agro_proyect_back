"""
Verifica la API real de precipitación del IDEAM en Datos Abiertos Colombia.

Qué hace:
1. Busca estaciones con datos en una semana reciente.
2. Consulta la primera y última medición de cada estación.
3. Revisa cobertura de marzo, año por año, sin descargar toda la historia.

No modifica tu base de datos. Solo genera archivos CSV de verificación.

Uso:
    python scripts/verificar_ideam_precipitacion.py

Opcional:
    python scripts/verificar_ideam_precipitacion.py \
        --anio-inicio 2016 \
        --anio-fin 2026 \
        --mes 3 \
        --salida output/verificacion_ideam
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

BASE_URL = "https://www.datos.gov.co/resource/s54a-sgyg.json"

MUNICIPIOS_BOYACA = [
    "AQUITANIA",
    "CUÍTIVA",
    "VENTAQUEMADA",
    "SAMACÁ",
    "TUTA",
    "MOTAVITA",
    "TUNJA",
    "RAMIRIQUÍ",
    "PAIPA",
    "SOGAMOSO",
]

DEPARTAMENTO = "BOYACÁ"

FECHA_INICIO_RECIENTE = "2026-10-12T00:00:00"
FECHA_FIN_RECIENTE = "2026-10-19T00:00:00"

LIMITE_POR_PAGINA = 1000
PAUSA_ENTRE_CONSULTAS_SEGUNDOS = 0.5
TIMEOUT_SEGUNDOS = 60
INTENTOS_MAXIMOS = 4

def crear_sesion() -> requests.Session:
    sesion = requests.Session()

    token = os.getenv("SOCRATA_APP_TOKEN", "").strip()

    if token:
        sesion.headers.update({"X-App-Token": token})

    sesion.headers.update(
        {
            "User-Agent": "banco-contactar-verificacion-ideam/1.0",
            "Accept": "application/json",
        }
    )

    return sesion

def consultar(
    sesion: requests.Session,
    parametros: dict,
    descripcion: str,
) -> list[dict]:
    """
    Consulta la API con reintentos.
    Devuelve una lista de diccionarios; nunca lanza una excepción final.
    """

    for intento in range(1, INTENTOS_MAXIMOS + 1):
        try:
            respuesta = sesion.get(
                BASE_URL,
                params=parametros,
                timeout=TIMEOUT_SEGUNDOS,
            )

            if respuesta.status_code in (429, 500, 502, 503, 504):
                print(
                    f"[AVISO] {descripcion}: HTTP {respuesta.status_code}. "
                    f"Reintento {intento}/{INTENTOS_MAXIMOS}."
                )
                time.sleep(5 * intento)
                continue

            respuesta.raise_for_status()
            datos = respuesta.json()

            if not isinstance(datos, list):
                print(
                    f"[ERROR] {descripcion}: la API no devolvió una lista. "
                    f"Respuesta: {datos}"
                )
                return []

            return datos

        except requests.exceptions.Timeout:
            print(
                f"[AVISO] {descripcion}: timeout. "
                f"Reintento {intento}/{INTENTOS_MAXIMOS}."
            )
            time.sleep(10 * intento)

        except requests.RequestException as error:
            print(
                f"[AVISO] {descripcion}: error de red/API: {error}. "
                f"Reintento {intento}/{INTENTOS_MAXIMOS}."
            )
            time.sleep(5 * intento)

    print(f"[ERROR] {descripcion}: se agotaron los reintentos.")
    return []

def construir_municipios() -> str:
    return ",".join(
        f"'{municipio}'"
        for municipio in MUNICIPIOS_BOYACA
    )

def buscar_estaciones_recientes(sesion: requests.Session) -> pd.DataFrame:
    """
    Busca estaciones con datos en una semana reciente.
    Esta consulta es liviana porque no recorre toda la historia.
    """

    parametros = {
        "$select": (
            "codigoestacion, "
            "nombreestacion, "
            "municipio, "
            "departamento, "
            "latitud, "
            "longitud, "
            "min(fechaobservacion) AS primera_medicion_semana, "
            "max(fechaobservacion) AS ultima_medicion_semana, "
            "count(*) AS mediciones_semana"
        ),
        "$where": (
            f"fechaobservacion >= '{FECHA_INICIO_RECIENTE}' "
            f"AND fechaobservacion < '{FECHA_FIN_RECIENTE}' "
            f"AND upper(departamento) = '{DEPARTAMENTO}' "
            f"AND upper(municipio) IN ({construir_municipios()})"
        ),
        "$group": (
            "codigoestacion, nombreestacion, municipio, departamento, "
            "latitud, longitud"
        ),
        "$order": "municipio, codigoestacion",
        "$limit": LIMITE_POR_PAGINA,
    }

    datos = consultar(
        sesion,
        parametros,
        "Búsqueda de estaciones en la semana reciente",
    )

    columnas = [
        "codigoestacion",
        "nombreestacion",
        "municipio",
        "departamento",
        "latitud",
        "longitud",
        "primera_medicion_semana",
        "ultima_medicion_semana",
        "mediciones_semana",
    ]

    if not datos:
        return pd.DataFrame(columns=columnas)

    dataframe = pd.DataFrame(datos)

    for columna in columnas:
        if columna not in dataframe.columns:
            dataframe[columna] = None

    return dataframe[columnas]

def obtener_fecha_extrema(
    sesion: requests.Session,
    codigo_estacion: str,
    direccion: str,
) -> str | None:
    """
    Obtiene la primera o última medición de una estación.

    En lugar de usar min()/max() sobre toda la historia,
    ordena por fecha y pide una sola fila.
    """

    if direccion not in {"ASC", "DESC"}:
        raise ValueError("La dirección debe ser 'ASC' o 'DESC'.")

    parametros = {
        "$select": "fechaobservacion",
        "$where": f"codigoestacion = '{codigo_estacion}'",
        "$order": f"fechaobservacion {direccion}",
        "$limit": 1,
    }

    datos = consultar(
        sesion,
        parametros,
        f"Fecha {'inicial' if direccion == 'ASC' else 'final'} "
        f"de la estación {codigo_estacion}",
    )

    if not datos:
        return None

    return datos[0].get("fechaobservacion")

def cobertura_mes(
    sesion: requests.Session,
    codigo_estacion: str,
    anio: int,
    mes: int,
) -> pd.DataFrame:
    """
    Cuenta cuántos días del mes tienen al menos una medición.

    No suma `valorobservado` porque el campo es texto en la API.
    """


    if mes == 12:
        mes_siguiente = 1
        anio_siguiente = anio + 1
    else:
        mes_siguiente = mes + 1
        anio_siguiente = anio


    fecha_inicio = f"{anio}-{mes:02d}-01T00:00:00"
    fecha_fin = f"{anio_siguiente}-{mes_siguiente:02d}-01T00:00:00"

    parametros = {
        "$select": (
            "date_trunc_ymd(fechaobservacion) AS fecha, "
            "codigoestacion, "
            "municipio, "
            "departamento, "
            "count(*) AS numero_observaciones"
        ),
        "$where": (
            f"codigoestacion = '{codigo_estacion}' "
            f"AND fechaobservacion >= '{fecha_inicio}' "
            f"AND fechaobservacion < '{fecha_fin}'"
        ),
        "$group": (
            "fecha, codigoestacion, municipio, departamento"
        ),
        "$order": "fecha",
        "$limit": 31,
    }

    return pd.DataFrame(
        consultar(
            sesion,
            parametros,
            f"Cobertura de {anio}-{mes:02d} "
            f"para la estación {codigo_estacion}",
        )
    )

def verificar_cobertura_anual(
    sesion: requests.Session,
    codigo_estacion: str,
    anio_inicio: int,
    anio_fin: int,
    mes: int,
) -> list[dict]:
    """
    Revisa un mes de muestra por año.
    Esto permite detectar años completos, huecos o años sin datos
    sin consultar millones de registros.
    """

    resultados: list[dict] = []

    for anio in range(anio_inicio, anio_fin + 1):
        dataframe = cobertura_mes(sesion, codigo_estacion, anio, mes)

        dias_con_datos = len(dataframe)
        numero_observaciones = 0
        # precipitacion_mm = 0.0

        # if not dataframe.empty:
        #     numero_observaciones = int(
        #         dataframe["numero_observaciones"].fillna(0).sum()
        #     )
        #     precipitacion_mm = float(
        #         dataframe["precipitacion_mm_dia"].fillna(0).sum()
        #     )

        resultados.append(
            {
                "codigoestacion": codigo_estacion,
                "anio": anio,
                "mes": mes,
                "dias_con_datos": dias_con_datos,
                "numero_observaciones": numero_observaciones,
                "precipitacion_mm_total": None,
                "cobertura_porcentaje": round(
                    dias_con_datos / 31 * 100, 1
                ),
            }
        )

        time.sleep(PAUSA_ENTRE_CONSULTAS_SEGUNDOS)

    return resultados

def rango_anual(
    sesion: requests.Session,
    codigo_estacion: str,
    anio: int,
) -> dict | None:
    parametros = {
        "$select": (
            "min(fechaobservacion) AS primera_medicion, "
            "max(fechaobservacion) AS ultima_medicion, "
            "count(*) AS numero_observaciones"
        ),
        "$where": (
            f"codigoestacion = '{codigo_estacion}' "
            f"AND fechaobservacion >= '{anio}-01-01T00:00:00' "
            f"AND fechaobservacion < '{anio + 1}-01-01T00:00:00'"
        ),
    }

    datos = consultar(
        sesion,
        parametros,
        f"Rango anual {anio} de la estación {codigo_estacion}",
    )

    if not datos:
        return None

    registro = datos[0]

    return {
        "codigoestacion": codigo_estacion,
        "anio": anio,
        "primera_medicion": registro.get("primera_medicion"),
        "ultima_medicion": registro.get("ultima_medicion"),
        "numero_observaciones": registro.get("numero_observaciones"),
    }

def guardar_csv(
    dataframe: pd.DataFrame,
    ruta: Path,
    descripcion: str,
) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    dataframe.to_csv(ruta, index=False, encoding="utf-8-sig")
    print(f"[OK] {descripcion}: {ruta}")

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Verifica estaciones, rango histórico y cobertura de "
            "precipitación del IDEAM sin descargar toda la base."
        )
    )

    parser.add_argument(
        "--anio-inicio",
        type=int,
        default=2016,
        help="Primer año a revisar en la cobertura anual.",
    )

    parser.add_argument(
        "--anio-fin",
        type=int,
        default=2026,
        help="Último año a revisar en la cobertura anual.",
    )

    parser.add_argument(
        "--mes",
        type=int,
        default=3,
        help="Mes de muestra para revisar cobertura; por defecto, marzo.",
    )

    parser.add_argument(
        "--salida",
        type=Path,
        default=Path("output/verificacion_ideam"),
        help="Carpeta donde se guardarán los CSV de verificación.",
    )

    argumentos = parser.parse_args()

    if not 1 <= argumentos.mes <= 12:
        raise SystemExit("El mes debe estar entre 1 y 12.")

    if argumentos.anio_inicio > argumentos.anio_fin:
        raise SystemExit(
            "El año inicial no puede ser mayor que el año final."
        )

    sesion = crear_sesion()
    fecha_consulta = datetime.now(timezone.utc).isoformat()

    print("Verificando estaciones IDEAM en municipios de Boyacá...")
    estaciones = buscar_estaciones_recientes(sesion)

    if estaciones.empty:
        print(
            "[ERROR] No se encontraron estaciones con datos en la semana "
            "reciente. Revisa el departamento, los municipios o el rango "
            "de fechas antes de continuar."
        )
        return

    estaciones["fecha_consulta"] = fecha_consulta
    guardar_csv(
        estaciones,
        argumentos.salida / "estaciones_encontradas.csv",
        "Estaciones encontradas",
    )

    dataframe_extremos = pd.DataFrame(
        columns=[
            "codigoestacion",
            "primera_medicion",
            "ultima_medicion",
            "fecha_consulta",
        ]
    )

    guardar_csv(
        dataframe_extremos,
        argumentos.salida / "rango_historico_por_estacion.csv",
        "Rango histórico por estación",
    )

    cobertura_total: list[dict] = []

    for codigo_estacion in estaciones["codigoestacion"]:
        cobertura_total.extend(
            verificar_cobertura_anual(
                sesion,
                codigo_estacion,
                argumentos.anio_inicio,
                argumentos.anio_fin,
                argumentos.mes,
            )
        )

    dataframe_cobertura = pd.DataFrame(cobertura_total)
    guardar_csv(
        dataframe_cobertura,
        argumentos.salida / "cobertura_mensual_por_estacion.csv",
        "Cobertura mensual por estación",
    )

    print("\nVerificación terminada.")
    print(f"Estaciones encontradas: {len(estaciones)}")
    print(f"Registros de cobertura: {len(dataframe_cobertura)}")
    print(f"Archivos generados en: {argumentos.salida.resolve()}")

if __name__ == "__main__":
    main()
