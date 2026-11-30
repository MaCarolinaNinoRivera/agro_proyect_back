#!/usr/bin/env python3
"""
Valida cobertura de datos descargados desde DHIME (IDEAM) para 2022 y 2024.

IMPORTANTE
----------
Este script usa el cliente Python `ideam-dhime`, que automatiza la descarga
desde el portal DHIME. No consulta datos.gov.co.

Requisitos:
    python -m pip install ideam-dhime pandas

Uso:
    python scripts/verificar_dhime_2022_2024.py --variable-id ID_VARIABLE

El ID de variable debe corresponder al parámetro de precipitación deseado en
el catálogo de variables DHIME. No se fija por defecto porque debe confirmarse
en el catálogo de DHIME para evitar descargar una variable equivocada.

El cliente DHIME puede descargar desde la fecha inicial hasta el histórico
disponible. El script filtra localmente los años 2022 y 2024 después de la
descarga. Puede tardar y requiere que Chrome/Selenium funcione en el equipo.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import pandas as pd

ESTACIONES = {
    "0035160020": "LLANO ALARCON",
    "0024035410": "SOGAMOSO - AUT",
    "0035095120": "AQUITANIA - AUT",
    "0035195060": "TOQUILLA - AUT",
    "0035235050": "TAMARA - AUT",
}

ANIOS = (2022, 2024)
SALIDA_DIR = Path("output")
DATOS_DIR = Path("output/dhime_descargas")
PAUSA_SEGUNDOS = 2


def normalizar_codigo(codigo: object) -> str:
    digitos = re.sub(r"\D", "", str(codigo))
    return digitos.zfill(10)


def buscar_columna_fecha(df: pd.DataFrame) -> str | None:
    candidatos = [
        "fecha", "fechaobservacion", "fecha observacion",
        "fecha_hora", "fecha hora", "datetime", "date", "timestamp",
    ]
    columnas = {str(c).strip().lower(): str(c) for c in df.columns}
    for candidato in candidatos:
        if candidato in columnas:
            return columnas[candidato]

    # DHIME puede entregar encabezados con variantes de fecha/hora.
    for c in df.columns:
        nombre = str(c).strip().lower()
        if "fecha" in nombre or "date" in nombre or "time" in nombre:
            return str(c)
    return None


def leer_csv_flexible(ruta: Path) -> pd.DataFrame:
    errores = []
    for encoding in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        for sep in (",", ";", "\t"):
            try:
                df = pd.read_csv(ruta, encoding=encoding, sep=sep, low_memory=False)
                if len(df.columns) > 1:
                    return df
            except Exception as exc:
                errores.append(str(exc))
    raise ValueError(
        f"No pude interpretar el CSV {ruta}. Últimos errores: {errores[-3:]}"
    )


def archivos_csv(ruta: Path) -> list[Path]:
    return [
        p for p in ruta.rglob("*.csv")
        if p.is_file() and not p.name.startswith("~$")
    ]


def analizar_archivos(rutas: list[Path]) -> tuple[list[dict], list[dict]]:
    frames = []
    errores = []

    for ruta in rutas:
        try:
            df = leer_csv_flexible(ruta)
            col_fecha = buscar_columna_fecha(df)
            if not col_fecha:
                errores.append({
                    "archivo": str(ruta),
                    "error": "No se identificó una columna de fecha",
                    "columnas": " | ".join(map(str, df.columns)),
                })
                continue

            fechas = pd.to_datetime(df[col_fecha], errors="coerce", dayfirst=True)
            validas = fechas.notna()
            if not validas.any():
                errores.append({
                    "archivo": str(ruta),
                    "error": f"No se pudieron interpretar fechas en '{col_fecha}'",
                    "columnas": " | ".join(map(str, df.columns)),
                })
                continue

            df = df.loc[validas].copy()
            df["_fecha_parseada"] = fechas.loc[validas]
            df["_archivo_origen"] = str(ruta)
            frames.append(df)
        except Exception as exc:
            errores.append({
                "archivo": str(ruta),
                "error": str(exc),
                "columnas": "",
            })

    if not frames:
        return [], errores

    datos = pd.concat(frames, ignore_index=True)
    datos["_anio"] = datos["_fecha_parseada"].dt.year
    datos["_dia"] = datos["_fecha_parseada"].dt.strftime("%Y-%m-%d")
    datos = datos[datos["_anio"].isin(ANIOS)]

    resumen = []
    for codigo, nombre in ESTACIONES.items():
        # La estación puede venir en una columna de código, o el archivo puede
        # llevar el código/nombre en el nombre del archivo.
        cols_codigo = [
            c for c in datos.columns
            if any(x in str(c).lower() for x in ("codigoestacion", "codigo_estacion", "idestacion", "station_code"))
        ]

        if cols_codigo:
            mascara = pd.Series(False, index=datos.index)
            for col in cols_codigo:
                mascara |= datos[col].astype(str).map(normalizar_codigo).eq(codigo)
            subset_estacion = datos[mascara]
        else:
            patron = re.compile(re.escape(codigo[-8:]))
            indices = datos["_archivo_origen"].astype(str).map(
                lambda x: bool(patron.search(Path(x).name))
            )
            subset_estacion = datos[indices]

        for anio in ANIOS:
            anual = subset_estacion[subset_estacion["_anio"] == anio]
            dias = int(anual["_dia"].nunique())
            dias_esperados = 366 if anio == 2024 else 365
            resumen.append({
                "codigoestacion": codigo,
                "nombre_estacion": nombre,
                "anio": anio,
                "dias_con_datos": dias,
                "dias_calendario": dias_esperados,
                "cobertura_dias_pct": round(dias / dias_esperados * 100, 2),
                "filas_en_archivos": int(len(anual)),
                "estado": "CON_DATOS" if dias else "SIN_DATOS_EN_ARCHIVOS",
                "nota": (
                    "Conteo según archivos descargados; no prueba que DHIME no tenga datos "
                    "si la estación no quedó identificada en el CSV."
                ),
            })

    return resumen, errores


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Descarga desde DHIME y valida cobertura de 2022 y 2024."
    )
    parser.add_argument(
        "--variable-id",
        type=int,
        required=True,
        help="ID de la variable DHIME que se desea validar (confirmar en el catálogo).",
    )
    parser.add_argument(
        "--sin-descargar",
        action="store_true",
        help="Solo analiza CSV existentes en output/dhime_descargas.",
    )
    args = parser.parse_args()

    DATOS_DIR.mkdir(parents=True, exist_ok=True)
    SALIDA_DIR.mkdir(parents=True, exist_ok=True)

    if not args.sin_descargar:
        try:
            from ideam_dhime import download_dhime_data
        except ImportError:
            print(
                "Falta instalar el cliente DHIME. Ejecuta:\n"
                "  python -m pip install ideam-dhime pandas",
                file=sys.stderr,
            )
            return 2

        print("Fuente: portal DHIME del IDEAM (no datos.gov.co)")
        print(f"Variable DHIME ID: {args.variable_id}")
        print(f"Carpeta de descargas: {DATOS_DIR.resolve()}")
        print(
            "Se solicitará el histórico desde 01/01/2022; luego se filtrarán "
            "localmente los años 2022 y 2024."
        )

        for codigo, nombre in ESTACIONES.items():
            print(f"\n[DHIME] Descargando {codigo} - {nombre}...")
            try:
                resultado = download_dhime_data(
                    download_path=str(DATOS_DIR),
                    station_code=codigo[-8:],
                    variable_id=args.variable_id,
                    min_date="01/01/2022",
                )
                print(f"[DHIME] Resultado: {resultado}")
            except Exception as exc:
                import traceback

                print(
                    f"[ERROR] {codigo}: {type(exc).__name__}: {exc!r}",
                    file=sys.stderr,
                )
                traceback.print_exc()
            time.sleep(PAUSA_SEGUNDOS)

    rutas = archivos_csv(DATOS_DIR)
    if not rutas:
        print(
            f"No encontré archivos CSV en {DATOS_DIR.resolve()}.\n"
            "Verifica que DHIME haya generado archivos y vuelve a ejecutar "
            "con --sin-descargar para analizarlos.",
            file=sys.stderr,
        )
        return 1

    resumen, errores = analizar_archivos(rutas)
    if resumen:
        salida_resumen = SALIDA_DIR / "verificacion_dhime_2022_2024.csv"
        pd.DataFrame(resumen).to_csv(
            salida_resumen, index=False, encoding="utf-8-sig"
        )
        print(f"\n[OK] Resumen generado: {salida_resumen.resolve()}")
        print(pd.DataFrame(resumen).to_string(index=False))
    else:
        print(
            "No fue posible construir el resumen. Revisa los CSV y sus columnas.",
            file=sys.stderr,
        )

    if errores:
        salida_errores = SALIDA_DIR / "errores_lectura_dhime.csv"
        pd.DataFrame(errores).to_csv(
            salida_errores, index=False, encoding="utf-8-sig"
        )
        print(f"\n[AVISO] Detalles de lectura: {salida_errores.resolve()}")
        print(pd.DataFrame(errores).to_string(index=False))

    return 0 if resumen else 1


if __name__ == "__main__":
    raise SystemExit(main())
