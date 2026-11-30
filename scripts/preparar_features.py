import os
import glob
import pandas as pd

def procesar_pipeline_nacional(output_dir: str = "output") -> None:
    patron = os.path.join(output_dir, "lluvias_departamento_*.csv")
    archivos = glob.glob(patron)

    if not archivos:
        raise SystemExit(f"❌ No se encontraron resúmenes municipales en '{output_dir}/'.")

    print("=== Generando features de lluvia ===")
    dataframes_consolidados = []

    for ruta in archivos:
        nombre_arch = os.path.basename(ruta)
        df = pd.read_csv(ruta)
        

        if df.empty:
            continue

        df["fecha"] = pd.to_datetime(df["fecha"])
        df["municipio"] = (df["municipio"].astype(str).str.strip().str.upper())
        df = df.sort_values(["departamento", "municipio", "fecha"])

        # Agrupación por localización para aplicar tu reindexación temporal continua
        for (departamento, municipio), grupo in df.groupby(["departamento", "municipio"]):
            grupo = grupo.set_index("fecha")

            fecha_inicio = grupo.index.min()
            fecha_fin = grupo.index.max()

            # 1. Crear el calendario continuo sin huecos
            calendario = pd.date_range(fecha_inicio, fecha_fin, freq="D")
            
            # 2. Reindexar el grupo. Los días sin registros se llenarán con NaN
            grupo = grupo.reindex(calendario)
            grupo.index.name = "fecha"

            grupo["departamento"] = departamento
            grupo["municipio"] = municipio

            grupo["numero_estaciones"] = grupo["numero_estaciones"].fillna(0)
            grupo["numero_observaciones"] = grupo["numero_observaciones"].fillna(0)

            grupo["tiene_dato"] = grupo["lluvia_promedio_mm"].notna().astype(int)

            grupo["lluvia_lag_7d"] = grupo["lluvia_promedio_mm"].shift(7)
            grupo["lluvia_lag_14d"] = grupo["lluvia_promedio_mm"].shift(14)

            grupo["lluvia_acum_7d_prom"] = (
                grupo["lluvia_promedio_mm"]
                .rolling("7D", min_periods=5)
                .sum()
            )

            grupo["lluvia_acum_30d_prom"] = (
                grupo["lluvia_promedio_mm"]
                .rolling("30D", min_periods=15)
                .sum()
            )

            grupo["lluvia_acum_7d_med"] = (
                grupo["lluvia_mediana_mm"]
                .rolling("7D", min_periods=5)
                .sum()
            )

            grupo["lluvia_acum_30d_med"] = (
                grupo["lluvia_mediana_mm"]
                .rolling("30D", min_periods=15)
                .sum()
            )

            grupo["dias_con_datos_7d"] = (
                grupo["tiene_dato"]
                .rolling("7D")
                .sum()
            )

            grupo["dias_con_datos_30d"] = (
                grupo["tiene_dato"]
                .rolling("30D")
                .sum()
            )

            grupo["mes"] = grupo.index.month
            grupo["semana_anio"] = (
                grupo.index.isocalendar().week.astype(int)
            )

            grupo = grupo.reset_index()

            dataframes_consolidados.append(grupo)
            
        print(f"   ✅ Features calculadas e imputadas para: {nombre_arch}")

    if not dataframes_consolidados:
        print("❌ No se generaron registros en el pipeline.")
        return

    # 6. UNIFICACIÓN DE LA MATRIZ MAESTRA
    print("\n=== Uniéndolo todo en la Matriz Maestra ===")
    matriz_nacional = pd.concat(dataframes_consolidados, ignore_index=True)
    matriz_nacional = matriz_nacional.sort_values(["departamento", "municipio", "fecha"]).reset_index(drop=True)

    ruta_matriz_final = os.path.join(output_dir, "matriz_nacional_lightgbm.csv")
    matriz_nacional.to_csv(ruta_matriz_final, index=False)

    print(f"==================================================")
    print(f"¡PROCESO EN LOTE COMPLETADO CON ÉXITO!")
    print(f"Matriz guardada en: {ruta_matriz_final}")
    print(f"Total de registros para LightGBM: {len(matriz_nacional)}")
    print(f"==================================================")
    print(matriz_nacional[['fecha', 'municipio', 'lluvia_promedio_mm', 'lluvia_acum_7d_prom']].head(3))

if __name__ == "__main__":
    procesar_pipeline_nacional()
