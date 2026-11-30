from functools import lru_cache
from typing import Optional

from fastapi import APIRouter, Body, Depends, Query, status

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual, requerir_roles
from src.adapters.outbound.database.pronosticos_repository import PronosticosRepository
from src.application.pronosticos_use_cases import AdministracionModeloUseCases, MetricasModeloUseCases
from src.ml.entrenar import ejecutar_entrenamiento
from src.ml.evaluar import ejecutar_evaluacion
from src.ml.predecir import ejecutar_prediccion

router = APIRouter(prefix="/api/v1/ml", tags=["Modelo de pronóstico (administración)"])
SOLO_ADMIN = Depends(requerir_roles(["ADMIN"]))
TIPO_AYUDA = "lightgbm_global (por ciudad, el actual) o lightgbm_semanal_central (por central). Por defecto, el global."

@lru_cache
def get_metricas_ml() -> MetricasModeloUseCases:
    return MetricasModeloUseCases(PronosticosRepository())


@lru_cache
def get_admin_ml() -> AdministracionModeloUseCases:
    return AdministracionModeloUseCases(PronosticosRepository(), ejecutar_entrenamiento,
                                        ejecutar_prediccion, ejecutar_evaluacion)

@router.post("/entrenar", status_code=status.HTTP_202_ACCEPTED)
def entrenar(tipo: Optional[str] = Query(None, description=TIPO_AYUDA), _admin: dict = SOLO_ADMIN,
             uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Entrena un retador ya, en segundo plano (el central puede tardar varios minutos). Solo reemplaza al campeón si es mejor."""
    return uc.ejecutar("ENTRENAMIENTO", en_segundo_plano=True, tipo_modelo=tipo)

@router.post("/predecir")
def predecir(tipo: Optional[str] = Query(None, description=TIPO_AYUDA), _admin: dict = SOLO_ADMIN,
             uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Recalcula ya los pronósticos con el campeón del tipo."""
    return uc.ejecutar("PREDICCION", en_segundo_plano=False, tipo_modelo=tipo)

@router.post("/evaluar")
def evaluar(tipo: Optional[str] = Query(None, description=TIPO_AYUDA), _admin: dict = SOLO_ADMIN,
            uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Compara ya los pronósticos con los precios reales y actualiza el monitoreo."""
    return uc.ejecutar("EVALUACION", en_segundo_plano=False, tipo_modelo=tipo)

@router.get("/modelos")
def modelos(limite: int = Query(20, ge=1, le=100), _admin: dict = SOLO_ADMIN,
            uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Versiones entrenadas: estado (campeón, retirado, rechazado), datos usados y métricas."""
    return uc.modelos(limite)

@router.get("/modelos/{modelo_id}/metricas")
def metricas(modelo_id: int, por_producto: bool = Query(False), _admin: dict = SOLO_ADMIN,
             uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Métricas de la prueba: globales, o por producto y ciudad."""
    return uc.metricas(modelo_id, por_producto)

@router.get("/monitoreo")
def monitoreo(horizonte: int = Query(2), semanas: int = Query(12), ciudad: str = Query(""), producto: str = Query(""),
              mercado: str = Query(""), tipo: Optional[str] = Query(None, description=TIPO_AYUDA),
              _admin: dict = SOLO_ADMIN, uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Desempeño real semana a semana frente a la regla simple (global, o de un producto en una ciudad o central)."""
    return uc.monitoreo(horizonte, semanas, ciudad, producto, mercado, tipo)

@router.get("/confiabilidad")
def confiabilidad(horizonte: int = Query(2), tipo: Optional[str] = Query(None, description=TIPO_AYUDA),
                  _admin: dict = SOLO_ADMIN, uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Qué productos tienen las alertas encendidas, y por qué."""
    return uc.confiabilidad(horizonte, tipo)

@router.get("/ejecuciones")
def ejecuciones(tarea: Optional[str] = Query(None, description="ENTRENAMIENTO, PREDICCION o EVALUACION"),
                tipo: Optional[str] = Query(None, description=TIPO_AYUDA), limite: int = Query(30, ge=1, le=200),
                _admin: dict = SOLO_ADMIN, uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Bitácora de entrenamientos, predicciones y evaluaciones."""
    return uc.ejecuciones(tarea, limite, tipo)

@router.get("/alarmas")
def alarmas(pendientes: bool = Query(True), _admin: dict = SOLO_ADMIN,
            uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Avisos del sistema: datos raros, alertas apagadas, desempeño bajo, modelos rechazados."""
    return uc.alarmas(pendientes)

@router.patch("/alarmas/{alarma_id}/atender")
def atender(alarma_id: int, nota: Optional[str] = Body(None, embed=True), _admin: dict = SOLO_ADMIN,
            usuario_id: str = Depends(obtener_usuario_id_actual),
            uc: AdministracionModeloUseCases = Depends(get_admin_ml)):
    """Marca una alarma como atendida, con una nota opcional de qué se hizo."""
    return uc.atender_alarma(alarma_id, str(usuario_id), nota)

@router.get("/resumen")
def resumen(tipo: Optional[str] = Query(None, description=TIPO_AYUDA), _admin: dict = SOLO_ADMIN,
            uc: MetricasModeloUseCases = Depends(get_metricas_ml)):
    """
    Cabecera del tablero: el campeón y sus métricas de prueba (mejora, acierto y sensibilidad de las
    alertas, AUC, cobertura del rango), la última ejecución de cada tarea, las alarmas pendientes,
    cuántas series tienen las alertas encendidas y los pronósticos vigentes.
    """
    return uc.resumen(tipo)

@router.get("/metricas-produccion")
def metricas_produccion(tipo: Optional[str] = Query(None, description=TIPO_AYUDA),
                        semanas: int = Query(12, ge=1, le=104, description="Últimas N semanas evaluadas"),
                        _admin: dict = SOLO_ADMIN, uc: MetricasModeloUseCases = Depends(get_metricas_ml)):
    """
    Desempeño REAL por horizonte, con los pronósticos ya comparados con el precio que ocurrió:
    error (MAE, RMSE y mejora frente a la regla simple), precisión, sensibilidad y F1 por clase,
    errores graves y falsas alarmas, lo que vio el campesino (alertas mostradas), AUC y calidad del rango.
    """
    return uc.metricas_produccion(tipo, semanas)

@router.get("/matriz-confusion")
def matriz_confusion(horizonte: int = Query(2, description="1, 2 o 4 semanas"),
                     tipo: Optional[str] = Query(None, description=TIPO_AYUDA),
                     fuente: str = Query("produccion", description="'produccion' (pronósticos reales) o 'prueba' (entrenamiento)"),
                     semanas: int = Query(12, ge=1, le=104),
                     solo_mostradas: bool = Query(False, description="Lo que vio el campesino: solo las alertas que se mostraron"),
                     ciudad: str = Query(""), mercado: str = Query(""), producto: str = Query(""),
                     _admin: dict = SOLO_ADMIN, uc: MetricasModeloUseCases = Depends(get_metricas_ml)):
    """
    Matriz 3×3 (filas: lo anunciado; columnas: lo que pasó) con SUBE / ESTABLE / BAJA, usando el umbral
    de alerta del horizonte. Incluye precisión, sensibilidad y F1 por clase, exactitud, errores graves
    (anunció lo contrario), falsas alarmas y movimientos no anunciados.
    """
    return uc.matriz(tipo, horizonte, fuente, semanas, solo_mostradas, ciudad, mercado, producto)

@router.get("/importancia")
def importancia(tipo: Optional[str] = Query(None, description=TIPO_AYUDA), _admin: dict = SOLO_ADMIN):
    """
    Cuánto aporta cada variable (y cada familia: clima, temporada, abastecimiento…) a las
    predicciones del modelo en uso, por horizonte. Si el modelo es anterior a que se guardara
    al entrenar, se calcula desde sus árboles (la primera vez tarda unos segundos).
    """
    from fastapi import HTTPException
    from src.ml.comun import tipo as resolver_tipo
    from src.ml.importancia import del_campeon

    try:
        nombre = resolver_tipo(tipo or "lightgbm_semanal_central").nombre
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    resultado = del_campeon(nombre)
    if not resultado:
        raise HTTPException(status_code=404, detail="Todavía no hay un modelo en uso de este tipo: entrena uno.")
    return resultado

@router.get("/curva-umbrales")
def curva_umbrales(horizonte: int = Query(2, description="1, 2 o 4 semanas"),
                   tipo: Optional[str] = Query(None, description=TIPO_AYUDA),
                   fuente: str = Query("prueba", description="'prueba' (entrenamiento) o 'produccion' (cuando haya datos)"),
                   semanas: int = Query(26, ge=1, le=104),
                   _admin: dict = SOLO_ADMIN, uc: MetricasModeloUseCases = Depends(get_metricas_ml)):
    """
    Precisión, sensibilidad y F1 para umbrales de alerta del 2 % al 15 %, con el umbral actual y el
    de mejor F1. Sirve para decidir con datos desde qué cambio conviene avisar.
    """
    return uc.curva(tipo, horizonte, fuente, semanas)
