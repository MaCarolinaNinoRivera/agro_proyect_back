from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Set

@dataclass
class SemanaPiloto:
    numero: int
    desde: date
    hasta: date

    def estado(self, hoy: date) -> str:
        if hoy > self.hasta:
            return "cerrada"
        return "en_curso" if hoy >= self.desde else "futura"

def semanas(inicio: date, cantidad: int) -> List[SemanaPiloto]:
    return [SemanaPiloto(i + 1, inicio + timedelta(weeks=i), inicio + timedelta(weeks=i, days=6)) for i in range(cantidad)]

def participa(p: dict, s: SemanaPiloto) -> bool:
    """Cuenta en una semana si se unió antes de que terminara y no se retiró antes de que empezara."""
    unido, retirado = p["unido_en"], p.get("retirado_en")
    return unido <= s.hasta and (retirado is None or retirado >= s.desde)

def resumir(
    participantes: List[dict],
    actividad: Dict[str, Set[date]],
    inicio: date,
    cantidad_semanas: int,
    meta_pct: float,
    hoy: date,
) -> dict:
    """
    participantes: [{usuario_id, nombre, municipio, unido_en, retirado_en, ...}]
    actividad: usuario_id → días (hora de Colombia) en que registró un gasto o una venta vigente.
    """
    lista = semanas(inicio, cantidad_semanas)
    por_semana, filas = [], []

    for p in participantes:
        dias = actividad.get(str(p["usuario_id"]), set())
        marcas = []
        for s in lista:
            if s.estado(hoy) == "futura" or not participa(p, s):
                marcas.append(None)
            else:
                marcas.append(any(s.desde <= d <= s.hasta for d in dias))
        filas.append({**p, "semanas": marcas, "dias_con_registro": len(dias)})

    for i, s in enumerate(lista):
        estado = s.estado(hoy)
        cuentan = [f for f in filas if f["semanas"][i] is not None]
        activos = sum(1 for f in cuentan if f["semanas"][i])
        pct = round(activos / len(cuentan) * 100, 1) if cuentan else None
        por_semana.append({
            "numero": s.numero, "desde": s.desde, "hasta": s.hasta, "estado": estado,
            "participantes": len(cuentan), "activos": activos, "pct": pct,
            "cumple": None if pct is None or estado == "futura" else pct >= meta_pct,
        })

    cerradas = [s for s in por_semana if s["estado"] == "cerrada" and s["pct"] is not None]
    con_datos = [s for s in por_semana if s["pct"] is not None and s["estado"] != "futura"]
    promedio = round(sum(s["pct"] for s in con_datos) / len(con_datos), 1) if con_datos else None
    cumplidas = sum(1 for s in cerradas if s["cumple"])

    if not con_datos:
        estado, texto = "sin_empezar", f"El piloto empieza el {inicio.isoformat()}."
    elif len(cerradas) < cantidad_semanas:
        en_riesgo = any(not s["cumple"] for s in cerradas)
        estado = "en_riesgo" if en_riesgo else "en_curso"
        texto = (f"Van {len(cerradas)} de {cantidad_semanas} semanas cerradas; {cumplidas} llegaron a la meta."
                 + (" Una semana ya quedó por debajo: la meta (todas las semanas) no se puede cumplir, pero el piloto sigue dando aprendizajes." if en_riesgo else ""))
    elif cumplidas == cantidad_semanas:
        estado, texto = "cumplida", f"Meta cumplida: las {cantidad_semanas} semanas llegaron al {meta_pct:g} % o más."
    else:
        estado, texto = "no_cumplida", f"Meta no cumplida: {cumplidas} de {cantidad_semanas} semanas llegaron al {meta_pct:g} %."

    return {
        "semanas": por_semana,
        "participantes": filas,
        "veredicto": {"estado": estado, "texto": texto, "semanas_cumplidas": cumplidas,
                      "semanas_cerradas": len(cerradas), "promedio_pct": promedio, "meta_pct": meta_pct},
    }
