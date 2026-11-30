"""
Revisa los resultados de la verificación de estaciones IDEAM.

Genera:
1. Resumen por municipio y año.
2. Lista de estaciones con mejor cobertura.
3. Archivo listo para revisar en Excel.

Uso:
    python scripts/revisar_verificacion_ideam.py
"""

from pathlib import Path

import pandas as pd

CARPETA = Path("output/verificacion_ideam")

ARCHIVO_ESTACIONES = CARPETA / "estaciones_encontradas.csv"
ARCHIVO_COBERTURA = CARPETA / "cobertura_mensual_por_estacion.csv"


def main() -> None:
    if not ARCHIVO_ESTACIONES.exists():
        raise SystemExit(f"No existe el archivo: {ARCHIVO_ESTACIONES}")

    if not ARCHIVO_COBERTURA.exists():
        raise SystemExit(f"No existe el archivo: {ARCHIVO_COBERTURA}")

    estaciones = pd.read_csv(ARCHIVO_ESTACIONES)
    cobertura = pd.read_csv(ARCHIVO_COBERTURA)

    print("\n=== ESTACIONES ENCONTRADAS ===")
    print(f"Total de estaciones: {len(estaciones)}")
    print("\nColumnas disponibles:")
    print(estaciones.columns.tolist())

    print("\nPrimeras 10 estaciones:")
    print(
        estaciones[
            [
                "municipio",
                "codigoestacion",
                "nombreestacion",
                "latitud",
                "longitud",
                "mediciones_semana",
            ]
        ]
        .head(10)
        .to_string(index=False)
    )

    print("\n=== ESTACIONES POR MUNICIPIO ===")
    estaciones_por_municipio = (
        estaciones
        .groupby("municipio", as_index=False)
        .agg(
            numero_estaciones=("codigoestacion", "nunique"),
            mediciones_semana=("mediciones_semana", "sum"),
        )
        .sort_values("numero_estaciones", ascending=False)
    )

    print(estaciones_por_municipio.to_string(index=False))

    print("\n=== COBERTURA POR AÑO ===")
    cobertura_por_anio = (
        cobertura
        .groupby("anio", as_index=False)
        .agg(
            numero_estaciones=("codigoestacion", "nunique"),
            dias_con_datos=("dias_con_datos", "sum"),
            numero_observaciones=("numero_observaciones", "sum"),
            cobertura_promedio=("cobertura_porcentaje", "mean"),
        )
        .sort_values("anio")
    )

    cobertura_por_anio["cobertura_promedio"] = (
        cobertura_por_anio["cobertura_promedio"].round(1)
    )

    print(cobertura_por_anio.to_string(index=False))

    print("\n=== MEJORES ESTACIONES ===")

    cobertura_con_municipio = cobertura.merge(
        estaciones[
            [
                "codigoestacion",
                "municipio",
            ]
        ],
        on="codigoestacion",
        how="left",
    )

    mejores_estaciones = (
        cobertura_con_municipio
        .groupby(
            [
                "codigoestacion",
                "municipio",
            ],
            as_index=False,
        )
        .agg(
            anios_con_datos=("anio", "nunique"),
            dias_con_datos_total=("dias_con_datos", "sum"),
            cobertura_promedio=("cobertura_porcentaje", "mean"),
        )
        .sort_values(
            [
                "anios_con_datos",
                "dias_con_datos_total",
            ],
            ascending=[
                False,
                False,
            ],
        )
    )

    mejores_estaciones["cobertura_promedio"] = (
        mejores_estaciones["cobertura_promedio"].round(1)
    )

    print(
        mejores_estaciones
        .head(20)
        .to_string(index=False)
    )

    salida = CARPETA / "resumen_cobertura.csv"

    mejores_estaciones.to_csv(
        salida,
        index=False,
        encoding="utf-8-sig",
    )

    print(f"\n[OK] Resumen guardado en: {salida}")


if __name__ == "__main__":
    main()
