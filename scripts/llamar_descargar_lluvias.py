import os
from descargar_lluvias import descargar_lluvias_por_departamento

# Puedes inyectar aquí directamente tu token si no quieres usar variables de entorno:
# os.environ["SOCRATA_APP_TOKEN"] = "TU_APP_TOKEN_REAL"

DEPARTAMENTOS_COLOMBIA = [
    "BOYACA"
]

if __name__ == "__main__":
    print("🚀 INICIANDO DESCARGA METEOROLÓGICA REFORMADA (Periodo Corto: 2020-2026)")
    
    for depto in DEPARTAMENTOS_COLOMBIA:
        descargar_lluvias_por_departamento(
            departamento=depto, 
            ano_inicio=2020, 
            ano_fin=2026, 
            output_dir="output"
        )
        
    print("\n🏁 Proceso de descarga optimizado finalizado.")
