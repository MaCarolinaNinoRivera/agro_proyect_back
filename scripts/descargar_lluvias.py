import os
import time
import pandas as pd
from sodapy import Socrata
from concurrent.futures import ThreadPoolExecutor, as_completed

DATASET_ESTACIONES = "hp9r-jxuu"
DATASET_LLUVIA = "s54a-sgyg"

def obtener_estaciones_por_departamento(client, departamento):
    depto_query = departamento.upper().strip()
    depto_root = depto_query[:5]
    where_clause = f"upper(departamento) like '%{depto_root}%'"
    
    try:
        res = client.get(DATASET_ESTACIONES, select="codigo", where=where_clause, limit=5000)
        if not res:
            return []
        df_estaciones = pd.DataFrame.from_records(res)
        return df_estaciones['codigo'].unique().tolist()
    except Exception as e:
        print(f"⚠️ Error al consultar catálogo para {departamento}: {e}")
        return []

def descargar_chunk_seguro(codigos_chunk, fecha_ini, fecha_fin, app_token):
    """
    Descarga series de lluvia estación por estación y trimestre a trimestre
    para evitar timeouts en la API de Socrata.
    """
    client = Socrata("www.datos.gov.co", app_token, timeout=120)
    codigos_formateados = [str(c).strip().zfill(10) for c in codigos_chunk]
    
    ano_inicio = pd.to_datetime(fecha_ini).year
    ano_fin = pd.to_datetime(fecha_fin).year - 1
    
    bloques_estaciones = []
    
    for idx, codigo in enumerate(codigos_formateados):
        print(f" -> [{idx+1}/{len(codigos_formateados)}] Procesando flujo dedicado para estación: {codigo}")
        
        for ano in range(ano_inicio, ano_fin + 1):
            # Dividir el año en 4 trimestres para evitar timeouts masivos
            trimestres = [
                (f"{ano}-01-01", f"{ano}-04-01"),
                (f"{ano}-04-01", f"{ano}-07-01"),
                (f"{ano}-07-01", f"{ano}-10-01"),
                (f"{ano}-10-01", f"{ano+1}-01-01")
            ]
            
            for f_t_ini, f_t_fin in trimestres:
                f_ini_trim = f"{f_t_ini}T00:00:00.000"
                f_fin_trim = f"{f_t_fin}T00:00:00.000"

                offset = 0
                limit_bloque = 50000
                intentos = 0

                while True:
                    try:
                        records = client.get(
                            DATASET_LLUVIA,
                            select=(
                                "codigoestacion, "
                                "fechaobservacion, "
                                "valorobservado, "
                                "departamento, "
                                "municipio"
                            ),
                            where=(
                                f"codigoestacion = '{codigo}' "
                                f"AND fechaobservacion >= '{f_ini_trim}' "
                                f"AND fechaobservacion < '{f_fin_trim}'"
                            ),
                            limit=limit_bloque,
                            offset=offset,
                        )

                        if not records:
                            break

                        df_chunk = pd.DataFrame.from_records(records)
                        bloques_estaciones.append(df_chunk)

                        offset += limit_bloque
                        time.sleep(0.2)

                    except Exception as error:
                        intentos += 1
                        print(
                            f"[AVISO] {codigo} / {f_t_ini}: "
                            f"intento {intentos}: {error}"
                        )

                        if intentos >= 3:
                            print(
                                "[AVISO] Se continúa con el siguiente trimestre."
                            )
                            break

                        time.sleep(5 * intentos)
                    
    if not bloques_estaciones:
        print("❌ Error crítico: Ninguna estación retornó datos en los subperíodos.")
        return pd.DataFrame()

    df_temp = pd.concat(bloques_estaciones, ignore_index=True)

    df_temp['fechaobservacion'] = pd.to_datetime(df_temp['fechaobservacion']).dt.date
    df_temp['valorobservado'] = pd.to_numeric(df_temp['valorobservado'], errors='coerce')
    df_temp['numero_observaciones'] = 1
    df_temp["municipio"] = (df_temp["municipio"].astype(str).str.strip().str.upper())

    df_diario_estacion = df_temp.groupby(
        ['codigoestacion', 'departamento', 'municipio', 'fechaobservacion'],
        as_index=False,
    ).agg(
        lluvia_mm_dia=('valorobservado', 'sum'),
        numero_observaciones=('numero_observaciones', 'sum'),
    )

    print(f"    ✅ Extracción final exitosa para el chunk de estaciones.")
    return df_diario_estacion

def descargar_lluvias_por_departamento(departamento, ano_inicio=2020, ano_fin=2026, output_dir="output"):
    os.makedirs(output_dir, exist_ok=True)
    
    # Cargar el App Token desde las variables de entorno de tu Mac para evitar throttling
    app_token = os.getenv("SOCRATA_APP_TOKEN")
    client_maestro = Socrata("www.datos.gov.co", app_token, timeout=120)
    
    print(f"\n==================================================")
    print(f"⚡ PROCESANDO RED DEPARTAMENTAL: {departamento.upper()} ⚡")
    print(f"==================================================")
    
    lista_codigos = obtener_estaciones_por_departamento(client_maestro, departamento)
    if not lista_codigos:
        print(f"❌ Sin estaciones en el catálogo para {departamento}.")
        return False
        
    codigos_10d = [str(c).strip().zfill(10) for c in lista_codigos]
    print(f"-> Mapeadas {len(codigos_10d)} estaciones.")
    
    fecha_ini = f"{ano_inicio}-01-01T00:00:00.000"
    fecha_fin = f"{ano_fin + 1}-01-01T00:00:00.000" # Excluyente para el operador menor que (<)
    
    chunk_size = 40
    chunks_estaciones = [codigos_10d[i:i + chunk_size] for i in range(0, len(codigos_10d), chunk_size)]
    
    bloques_estaciones_totales = []
    max_hilos = 2 if app_token is None else 4  # Moderado si no hay token corporativo
    
    with ThreadPoolExecutor(max_workers=max_hilos) as executor:
        futuras_descargas = {
            executor.submit(descargar_chunk_seguro, chunk, fecha_ini, fecha_fin, app_token): idx 
            for idx, chunk in enumerate(chunks_estaciones)
        }
        
        for futura in as_completed(futuras_descargas):
            idx_chunk = futuras_descargas[futura]
            try:
                df_res_chunk = futura.result()
                if not df_res_chunk.empty:
                    bloques_estaciones_totales.append(df_res_chunk)
                    print(f"   ✅ Integrado paquete de estaciones #{idx_chunk + 1}")
            except Exception as exc:
                print(f"   ❌ Fallo crítico en el paquete #{idx_chunk + 1}: {exc}")

    if not bloques_estaciones_totales:
        print(f"❌ Cero registros recuperados para {departamento}.")
        return False
        
    # Consolidado de todas las estaciones
    df_estaciones_completo = pd.concat(bloques_estaciones_totales, ignore_index=True)
    
    # GUARDAR RESPALDO 1: Detalle diario por estación individual
    depto_clean = departamento.lower().replace(' ', '_')
    ruta_estaciones = os.path.join(output_dir, f"lluvia_diaria_estacion_{depto_clean}_{ano_inicio}_{ano_fin}.csv")
    df_estaciones_completo.to_csv(ruta_estaciones, index=False)
    print(f"💾 Guardado detalle por estaciones en: {ruta_estaciones}")
    
    # CORRECCIÓN 2: Resumir el municipio basándonos en las sumas diarias calculadas
    df_municipal_consolidado = df_estaciones_completo.groupby(
        ["departamento", "municipio", "fechaobservacion"], 
        as_index=False
    ).agg(
        lluvia_promedio_mm=("lluvia_mm_dia", "mean"),
        lluvia_mediana_mm=("lluvia_mm_dia", "median"),
        numero_estaciones=("codigoestacion", "nunique"),
        numero_observaciones=("numero_observaciones", "sum")
    )
    
    df_municipal_consolidado.columns = [
        "departamento", "municipio", "fecha", 
        "lluvia_promedio_mm", "lluvia_mediana_mm", 
        "numero_estaciones", "numero_observaciones"
    ]
    
    df_municipal_consolidado = df_municipal_consolidado.sort_values(['municipio', 'fecha']).reset_index(drop=True)
    
    # GUARDAR RESPALDO 2: Consolidado Municipal
    ruta_municipal = os.path.join(output_dir, f"lluvias_departamento_{depto_clean}_{ano_inicio}_{ano_fin}.csv")
    df_municipal_consolidado.to_csv(ruta_municipal, index=False)
    print(f"💾 Guardado resumen municipal en: {ruta_municipal}")
    
    return True
