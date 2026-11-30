from __future__ import annotations

import gzip
import hashlib
import json
from typing import Dict, List, Optional, Sequence

FAMILIAS: Dict[str, str] = {
    **{v: "Movimiento reciente" for v in ("r_1", "r_2", "r_4", "r_8")},
    **{v: "Distancia a lo normal" for v in ("desv_8", "desv_26")},
    **{v: "Temporada" for v in ("anual", "sen", "cos", "diciembre")},
    "vol_8": "Inestabilidad",
    **{v: "Dispersión de precios" for v in ("dispersion", "dispersion_rel")},
    **{v: "Abastecimiento" for v in ("ab_anual", "ab_4s_vs_52s", "ab_semana")},
    **{v: "Clima (El Niño / La Niña)" for v in ("oni_0", "oni_3", "oni_6")},
    **{v: "Calendario (festivos)" for v in ("festivos", "semana_santa")},
    **{v: "Otras centrales" for v in ("otras_r1", "otras_r4", "otras_suben", "bogota_r1", "brecha", "brecha_inusual")},
    **{v: "Qué producto y dónde" for v in ("producto", "mercado", "ciudad_clave", "grupo")},
}

NOMBRES: Dict[str, str] = {
    "r_1": "Cambio de la última semana",
    "r_2": "Cambio de las últimas 2 semanas",
    "r_4": "Cambio del último mes",
    "r_8": "Cambio de los últimos 2 meses",
    "desv_8": "Distancia al promedio de 2 meses",
    "desv_26": "Distancia al promedio de 6 meses",
    "anual": "Precio frente al de hace un año",
    "sen": "Semana del año (ciclo)",
    "cos": "Semana del año (ciclo)",
    "diciembre": "Es diciembre",
    "vol_8": "Qué tanto se ha movido (volatilidad)",
    "dispersion": "Diferencia entre el más caro y el más barato",
    "dispersion_rel": "Esa diferencia frente a lo normal",
    "ab_anual": "Abastecimiento frente al del año pasado",
    "ab_4s_vs_52s": "Abastecimiento reciente frente a lo normal",
    "ab_semana": "Cambio del abastecimiento en la semana",
    "oni_0": "El Niño / La Niña (último mes publicado)",
    "oni_3": "El Niño / La Niña hace 3 meses",
    "oni_6": "El Niño / La Niña hace 6 meses",
    "festivos": "Festivos en la semana",
    "semana_santa": "Semana Santa",
    "otras_r1": "Cambio del precio en las demás centrales (última semana)",
    "otras_r4": "Cambio del precio en las demás centrales (último mes)",
    "otras_suben": "En cuántas de las demás centrales subió el precio",
    "bogota_r1": "Cambio del precio en Corabastos (última semana)",
    "brecha": "Diferencia con el precio de las demás centrales",
    "brecha_inusual": "Esa diferencia frente a la de costumbre",
    "producto": "Qué producto es",
    "mercado": "En qué central",
    "ciudad_clave": "En qué ciudad",
    "grupo": "Grupo del producto",
}

def calcular(modelos: Dict) -> Dict[str, dict]:
    """
    Durante el entrenamiento (programador), con los Booster de LightGBM ya cargados.
    modelos: {horizonte: {"medio": Booster, "p10": Booster, "p90": Booster}}
    """
    return {
        str(h): _resumir(m["medio"].feature_name(),
                         m["medio"].feature_importance(importance_type="gain"),
                         m["medio"].feature_importance(importance_type="split"))
        for h, m in sorted(modelos.items(), key=lambda x: int(x[0]))
    }

def calcular_desde_texto(modelos_texto: Dict) -> Dict[str, dict]:
    """
    Sin LightGBM: desde el texto de los árboles (model_to_string) guardado en el artefacto.
    modelos_texto: {horizonte: {"medio": str, "p10": str, "p90": str}}
    """
    return {
        str(h): _resumir(*_ganancia_desde_texto(m["medio"]))
        for h, m in sorted(modelos_texto.items(), key=lambda x: int(x[0]))
    }

def _ganancia_desde_texto(texto: str) -> tuple:
    """
    Suma, por variable, la ganancia de todas las divisiones de todos los árboles (es lo mismo
    que feature_importance("gain") de LightGBM) y cuenta cuántas veces se usa ("split").
    """
    nombres: List[str] = []
    ganancia: List[float] = []
    usos: List[int] = []
    variables_del_arbol: List[int] = []
    for linea in texto.splitlines():
        if linea.startswith("feature_names="):
            nombres = linea.split("=", 1)[1].split()
            ganancia, usos = [0.0] * len(nombres), [0] * len(nombres)
        elif linea.startswith("split_feature="):
            variables_del_arbol = [int(x) for x in linea.split("=", 1)[1].split()]
        elif linea.startswith("split_gain="):
            for i, g in zip(variables_del_arbol, linea.split("=", 1)[1].split()):
                ganancia[i] += float(g)
                usos[i] += 1
            variables_del_arbol = []
        elif linea.startswith("end of trees"):
            break
    if not nombres:
        raise ValueError("El texto del modelo no trae los nombres de las variables (feature_names).")
    return nombres, ganancia, usos

def _resumir(nombres: Sequence[str], ganancia: Sequence[float], usos: Sequence[int]) -> dict:
    """Las variables y las familias ordenadas de mayor a menor aporte, en porcentaje del total."""
    total = float(sum(ganancia)) or 1.0

    variables: List[dict] = sorted(
        (
            {
                "variable": n,
                "nombre": NOMBRES.get(n, n),
                "familia": FAMILIAS.get(n, "Otras"),
                "pct": round(100 * float(g) / total, 2),
                "usos": int(u),
            }
            for n, g, u in zip(nombres, ganancia, usos)
        ),
        key=lambda v: -v["pct"],
    )
    por_familia: Dict[str, float] = {}
    for v in variables:
        por_familia[v["familia"]] = por_familia.get(v["familia"], 0.0) + v["pct"]
    familias = [{"familia": f, "pct": round(p, 2)} for f, p in sorted(por_familia.items(), key=lambda x: -x[1])]
    return {"familias": familias, "variables": variables}

_CALCULADAS: Dict[int, Dict[str, dict]] = {}

def del_campeon(tipo_modelo: str, repo=None) -> Optional[dict]:
    """
    Importancia del modelo en uso. Si se guardó al entrenar, se usa esa; si el modelo es
    anterior, se calcula desde los árboles guardados en el artefacto (sin reentrenar).
    """
    from src.ml.repositorio import RepositorioML

    repo = repo or RepositorioML()
    campeon = repo.campeon(tipo_modelo, con_artefacto=False)
    if not campeon:
        return None
    base = {"tipo": tipo_modelo, "version": campeon["version"], "modelo_id": campeon["id"]}

    guardada = (campeon.get("metricas") or {}).get("importancia")
    if guardada:
        return {**base, "fuente": "entrenamiento", "horizontes": guardada}

    if campeon["id"] not in _CALCULADAS:
        completo = repo.campeon(tipo_modelo, con_artefacto=True)
        _CALCULADAS[campeon["id"]] = calcular_desde_texto(_textos_del_artefacto(completo))
    return {**base, "fuente": "artefacto", "horizontes": _CALCULADAS[campeon["id"]]}

def _textos_del_artefacto(campeon: dict) -> Dict:
    """
    El texto de los árboles guardado en el artefacto, verificando su huella digital.
    No usa src.ml.artefacto.desempaquetar a propósito: ese convierte el texto en Booster de LightGBM.
    """
    datos = bytes(campeon["artefacto"])
    esperado = campeon.get("artefacto_sha256")
    if esperado and hashlib.sha256(datos).hexdigest() != esperado:
        raise ValueError("El artefacto del modelo no coincide con su huella digital.")
    contenido = json.loads(gzip.decompress(datos).decode("utf-8"))
    if contenido.get("formato") != 1:
        raise ValueError(f"Formato de artefacto no soportado: {contenido.get('formato')}")
    return contenido["modelos"]
