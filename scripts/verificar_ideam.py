"""
Verificación del dataset de precipitación del IDEAM (datos.gov.co, s54a-sgyg) ANTES de construir
la ingesta. No guarda nada: solo consulta y muestra resultados.

    python scripts/verificar_ideam.py
    python scripts/verificar_ideam.py --municipio TUNJA --desde 2024-01-01

Opcional, para evitar límites de la API: un token gratuito de datos.gov.co en IDEAM_APP_TOKEN.
"""

import argparse
import os
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

import requests

BASE = "https://www.datos.gov.co/resource/s54a-sgyg.json"
CAMPOS_ESPERADOS = {"codigoestacion", "codigosensor", "fechaobservacion", "valorobservado",
                    "nombreestacion", "departamento", "municipio", "latitud", "longitud",
                    "descripcionsensor", "unidadmedida"}


def consultar(params: dict) -> list:
    cabeceras = {"X-App-Token": os.environ["IDEAM_APP_TOKEN"]} if os.getenv("IDEAM_APP_TOKEN") else {}
    r = requests.get(BASE, params=params, headers=cabeceras, timeout=90)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def titulo(texto: str) -> None:
    print(f"\n{'=' * 90}\n{texto}\n{'=' * 90}")


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--municipio", default="TUNJA", help="Municipio en mayúsculas, como lo escribe el IDEAM")
    a.add_argument("--desde", default="2024-01-01")
    a.add_argument("--dias", type=int, default=7)
    args = a.parse_args()
    desde = date.fromisoformat(args.desde)
    hasta = desde + timedelta(days=args.dias)
    rango = f"fechaobservacion >= '{desde}T00:00:00' AND fechaobservacion < '{hasta}T00:00:00'"
    problemas = []

    # 1. Campos (prueba de Perplexity)
    titulo("1. Campos de una muestra")
    muestra = consultar({"$limit": 3})
    campos = set(muestra[0]) if muestra else set()
    print("Campos recibidos:", sorted(campos))
    faltan = CAMPOS_ESPERADOS - campos
    print("Faltan:", sorted(faltan) or "ninguno ✓")
    if faltan:
        problemas.append(f"Faltan campos: {sorted(faltan)}")
    print("descripcionsensor:", {m.get("descripcionsensor") for m in muestra}, "· unidadmedida:", {m.get("unidadmedida") for m in muestra})

    # 2. Filtro por fecha (prueba de Perplexity)
    titulo(f"2. Filtro por fecha ({desde} a {hasta})")
    filas = consultar({"$where": rango, "$limit": 5})
    print("Registros:", len(filas), "✓" if filas else "✗ ninguno")
    if not filas:
        problemas.append("El filtro por fecha no devolvió registros")

    # 3. Agregación diaria: ¿suma directa o hay que convertir el texto a número?
    titulo("3. Agregación diaria por estación (¿sum directo o con ::number?)")
    variante_ok = None
    for nombre, suma in (("sum(valorobservado)", "sum(valorobservado)"),
                         ("sum(valorobservado::number)", "sum(valorobservado::number)")):
        try:
            agregado = consultar({
                "$select": f"date_trunc_ymd(fechaobservacion) AS fecha, codigoestacion, "
                           f"{suma} AS lluvia_mm_dia, count(valorobservado) AS numero_observaciones",
                "$where": rango, "$group": "fecha, codigoestacion", "$order": "fecha, codigoestacion", "$limit": 100,
            })
            print(f"  {nombre:<30} → funciona ✓ ({len(agregado)} filas) · ejemplo: {agregado[:2]}")
            variante_ok = variante_ok or suma
        except RuntimeError as error:
            print(f"  {nombre:<30} → falla ✗ {str(error)[:150]}")
    if not variante_ok:
        problemas.append("Ninguna forma de sumar funcionó")
    print("Usar en la ingesta:", variante_ok)

    # 4. Un municipio, en detalle: sensores, frecuencia y valores
    titulo(f"4. Detalle de {args.municipio}: sensores, frecuencia de medición y valores")
    detalle = consultar({
        "$select": "codigoestacion, nombreestacion, codigosensor, fechaobservacion, valorobservado",
        "$where": f"{rango} AND upper(municipio) = '{args.municipio.upper()}'",
        "$order": "codigoestacion, codigosensor, fechaobservacion", "$limit": 50000,
    })
    print("Registros en el municipio:", len(detalle))
    if not detalle:
        problemas.append(f"Sin datos para {args.municipio} en ese rango: prueba otro municipio o fecha")
    else:
        # 4a. ¿Una estación con más de un sensor de lluvia? (sumarlos duplicaría la lluvia)
        sensores = defaultdict(set)
        for d in detalle:
            sensores[d["codigoestacion"]].add(d.get("codigosensor"))
        for est, sens in sensores.items():
            nombre = next(d["nombreestacion"] for d in detalle if d["codigoestacion"] == est)
            print(f"  Estación {est} ({nombre}): sensores {sorted(sens)}")
            if len(sens) > 1:
                problemas.append(f"La estación {est} tiene {len(sens)} sensores: agrupar también por codigosensor")

        # 4b. Frecuencia: minutos entre mediciones (144/día si es cada 10 min)
        por_serie = defaultdict(list)
        for d in detalle:
            por_serie[(d["codigoestacion"], d.get("codigosensor"))].append(d["fechaobservacion"][:16])
        for (est, sen), horas in por_serie.items():
            from datetime import datetime
            t = sorted({datetime.fromisoformat(h) for h in horas})
            pasos = Counter(int((b - a).total_seconds() // 60) for a, b in zip(t, t[1:]))
            paso = pasos.most_common(1)[0][0] if pasos else None
            por_dia = Counter(x.date() for x in t)
            esperadas = 1440 // paso if paso else None
            print(f"  {est}/{sen}: mide cada {paso} min (→ {esperadas} por día completo) · "
                  f"mediciones por día: min {min(por_dia.values())}, máx {max(por_dia.values())}")
            repetidas = len(horas) - len(set(horas))
            if repetidas:
                problemas.append(f"{est}/{sen}: {repetidas} mediciones repetidas en la misma hora (deduplicar antes de sumar)")

        # 4c. Valores: tipo, negativos, extremos
        valores = []
        no_numericos = 0
        for d in detalle:
            try:
                valores.append(float(d["valorobservado"]))
            except (TypeError, ValueError):
                no_numericos += 1
        if valores:
            print(f"  Valores: {len(valores)} numéricos, {no_numericos} no numéricos · min {min(valores)} · "
                  f"máx {max(valores)} · mediana {statistics.median(valores)} · ceros {sum(v == 0 for v in valores)}")
            negativos, extremos = sum(v < 0 for v in valores), sum(v > 50 for v in valores)
            if negativos:
                problemas.append(f"{negativos} valores negativos (descartarlos)")
            if extremos:
                problemas.append(f"{extremos} valores de más de 50 mm en una medición (revisar: posibles errores)")
            if no_numericos:
                problemas.append(f"{no_numericos} valores no numéricos")

    titulo("RESUMEN")
    if problemas:
        print("Revisar antes de construir la ingesta:")
        for p in problemas:
            print("  •", p)
    else:
        print("✓ Todo en orden: los campos, el filtro, la suma y los datos del municipio se ven bien.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
