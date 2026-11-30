from __future__ import annotations

from typing import List, Tuple

import lightgbm as lgb
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.neural_network import MLPClassifier, MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

SEMILLA = 42

PARAMETROS_LGBM = {
    "learning_rate": 0.03, "num_leaves": 31, "min_child_samples": 40,
    "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1,
    "lambda_l2": 1.0, "verbose": -1, "seed": SEMILLA,
}
MAXIMO_ARBOLES = 3000
PARADA_TEMPRANA = 100

def _preparar():
    return [SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True), StandardScaler()]

def ridge() -> object:
    return make_pipeline(*_preparar(), Ridge(alpha=1.0))

def mlp_regresion() -> object:
    return make_pipeline(*_preparar(), MLPRegressor(
        hidden_layer_sizes=(32, 16), alpha=1e-3, learning_rate_init=1e-3, max_iter=400,
        early_stopping=True, validation_fraction=0.15, n_iter_no_change=20, random_state=SEMILLA))

def lgbm_regresion(arboles: int) -> lgb.LGBMRegressor:
    return lgb.LGBMRegressor(objective="regression", n_estimators=arboles, **PARAMETROS_LGBM)

def logistica() -> object:
    return make_pipeline(*_preparar(), LogisticRegression(C=1.0, max_iter=2000))

def mlp_clasificacion() -> object:
    return make_pipeline(*_preparar(), MLPClassifier(
        hidden_layer_sizes=(32, 16), alpha=1e-3, learning_rate_init=1e-3, max_iter=400,
        early_stopping=True, validation_fraction=0.15, n_iter_no_change=20, random_state=SEMILLA))

def lgbm_clasificacion(arboles: int) -> lgb.LGBMClassifier:
    return lgb.LGBMClassifier(objective="binary", n_estimators=arboles, **PARAMETROS_LGBM)

def arboles_con_parada_temprana(es_clasificacion: bool, X_tr, y_tr, X_va, y_va) -> int:
    """Cuántos árboles usar: los que minimizan el error en datos que el modelo no vio."""
    modelo = (lgbm_clasificacion if es_clasificacion else lgbm_regresion)(MAXIMO_ARBOLES)
    modelo.fit(X_tr, y_tr, eval_set=[(X_va, y_va)],
               callbacks=[lgb.early_stopping(PARADA_TEMPRANA, verbose=False)])
    return max(50, int(modelo.best_iteration_ or MAXIMO_ARBOLES))

def calibrado_por_anios(fabrica, X, y, pliegues, metodo: str = "sigmoid"):
    """
    Clasificador calibrado (isotónica) con validación por años agrícolas. Equivale a
    CalibratedClassifierCV(ensemble=True): un modelo por pliegue, cada uno calibrado con el año
    que no vio, y la probabilidad final es su promedio. '70 %' debe significar 7 de cada 10 noches.
    Sin pliegues suficientes (menos de dos años con noches frías), se usa sin calibrar.
    """
    if not pliegues:
        return fabrica().fit(X, y)
    calibrado = CalibratedClassifierCV(estimator=fabrica(), method=metodo, cv=pliegues, ensemble=True)
    return calibrado.fit(X, y)

def pliegues_por_anio(anios: np.ndarray, estaciones: np.ndarray = None) -> List[Tuple[np.ndarray, np.ndarray]]:
    """
    Cada año agrícola de entrenamiento se predice con un modelo entrenado en los otros.
    Con un solo año de entrenamiento, se parte por grupos de estaciones (nunca al azar: días
    seguidos de la misma estación se parecen y harían trampa).
    """
    unicos = sorted(set(anios))
    if len(unicos) >= 2:
        return [(np.where(anios != a)[0], np.where(anios == a)[0]) for a in unicos]
    if estaciones is None or len(set(estaciones)) < 3:
        return []
    from sklearn.model_selection import GroupKFold
    return [(a, b) for a, b in GroupKFold(n_splits=3).split(np.zeros(len(estaciones)), groups=estaciones)]
