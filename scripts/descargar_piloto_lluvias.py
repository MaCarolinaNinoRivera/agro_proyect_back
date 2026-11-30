# scripts/descargar_piloto_lluvias.py

import os
from dotenv import load_dotenv
import pandas as pd
from sodapy import Socrata
from descargar_lluvias import descargar_chunk_seguro

load_dotenv()

token_prueba = os.getenv("SOCRATA_APP_TOKEN")
if token_prueba:
    print(f"✅ Token cargado exitosamente desde .env (Inicia con: {token_prueba[:4]}... | Longitud: {len(token_prueba)})")
else:
    print("❌ ADVERTENCIA: SOCRATA_APP_TOKEN no se encontró o está vacío en el .env")

ESTACIONES_PILOTO = [
    "0035090060",
    "0035095120",
    "0035160010",
    "0035167000",
    "0035195060",
]

ANO_INICIO = 2024
ANO_FIN = 2026

if __name__ == "__main__":
    app_token = os.getenv("SOCRATA_APP_TOKEN")

    fecha_ini = f"{ANO_INICIO}-01-01T00:00:00.000"
    fecha_fin = f"{ANO_FIN + 1}-01-01T00:00:00.000"

    print(f"=== EJECUTANDO DESCARGA PILOTO MASIVA (2024 - {ANO_FIN}) ===")
    
    try:
        resultado = descargar_chunk_seguro(
            codigos_chunk=ESTACIONES_PILOTO,
            fecha_ini=fecha_ini,
            fecha_fin=fecha_fin,
            app_token=app_token,
        )

        if resultado.empty:
            print("\n=== RECOLECCIÓN DE MUESTRA GENERAL (FALLBACK) ===")
            print("Pidiendo datos crudos globales para inspeccionar el formato actual de la API...")
            client = Socrata("www.datos.gov.co", app_token, timeout=30)
            sample = client.get("s54a-sgyg", select="codigoestacion, municipio, fechaobservacion", limit=3)
            print("Muestra real del servidor:")
            print(pd.DataFrame(sample).to_string(index=False))
        else:
            ruta_estaciones = (
                "output/lluvia_diaria_piloto_2024_2026.csv"
            )

            resultado.to_csv(
                ruta_estaciones,
                index=False,
            )

            print(
                f"[OK] Detalle por estación: {ruta_estaciones} "
                f"| Registros: {len(resultado)}"
            )

            resumen_municipal = resultado.groupby(
                [
                    "departamento",
                    "municipio",
                    "fechaobservacion",
                ],
                as_index=False,
            ).agg(
                lluvia_promedio_mm=("lluvia_mm_dia", "mean"),
                lluvia_mediana_mm=("lluvia_mm_dia", "median"),
                numero_estaciones=("codigoestacion", "nunique"),
                numero_observaciones=(
                    "numero_observaciones",
                    "sum",
                ),
            )

            resumen_municipal.columns = [
                "departamento",
                "municipio",
                "fecha",
                "lluvia_promedio_mm",
                "lluvia_mediana_mm",
                "numero_estaciones",
                "numero_observaciones",
            ]

            resumen_municipal = resumen_municipal.sort_values(
                [
                    "municipio",
                    "fecha",
                ]
            )

            ruta_municipal = (
                "output/lluvias_departamento_boyaca_piloto_2024_2026.csv"
            )

            resumen_municipal.to_csv(
                ruta_municipal,
                index=False,
            )

            print(
                f"[OK] Resumen municipal: {ruta_municipal} "
                f"| Registros: {len(resumen_municipal)}"
            )
            
    except Exception as global_err:
        print(f"\n❌ Error crítico durante la ejecución del script piloto: {global_err}")
