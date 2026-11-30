import csv
import io
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import mean
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.core.logger import logger

FUENTE = "SIPSA-P mensual (datos.gov.co)"
TAMANO_LOTE = 5000

COLUMNAS = {
    "fecha": ["fecha", "mes", "fechames", "periodo"],
    "grupo": ["grupo", "grupoalimento", "grupoproducto"],
    "producto": ["producto", "nombreproducto", "articulo", "alimento"],
    "mercado": ["mercado", "fuente", "centralmayorista", "plaza"],
    "precio": ["preciopromedioporkilogramo", "preciopromediokilogramo", "precioporkilogramo",
               "preciopromedio", "preciokg", "precio"],
}
PALABRA_CLAVE = {"fecha": "fecha", "producto": "producto", "mercado": "mercado", "precio": "precio"}
OBLIGATORIAS = ("fecha", "producto", "mercado", "precio")

class ArchivoInvalido(Exception):
    pass

def normalizar(texto) -> str:
    texto = unicodedata.normalize("NFKD", " ".join(str(texto or "").replace("*", " ").split()))
    return "".join(c for c in texto if not unicodedata.combining(c)).lower()

def _clave_columna(nombre: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalizar(nombre))

def leer_texto(crudo: bytes) -> str:
    """UTF-8 si se puede; si no, Latin-1 (como las bases del DANE)."""
    for codificacion in ("utf-8-sig", "latin-1"):
        try:
            return crudo.decode(codificacion)
        except UnicodeDecodeError:
            continue
    raise ArchivoInvalido("No se pudo leer la codificación del archivo.")

def ubicar_columnas(encabezado: list[str]) -> dict[str, int]:
    claves = [_clave_columna(c) for c in encabezado]
    ubicadas = {}
    for campo, opciones in COLUMNAS.items():
        for opcion in opciones:
            if opcion in claves:
                ubicadas[campo] = claves.index(opcion)
                break
    for campo, palabra in PALABRA_CLAVE.items():
        if campo in ubicadas:
            continue
        candidatas = [i for i, c in enumerate(claves) if palabra in c and i not in ubicadas.values()]
        if len(candidatas) == 1:
            ubicadas[campo] = candidatas[0]
        elif len(candidatas) > 1:
            raise ArchivoInvalido(
                f"Hay varias columnas que podrían ser '{campo}': {[encabezado[i] for i in candidatas]}. "
                "No se carga para no adivinar."
            )
    faltan = [c for c in OBLIGATORIAS if c not in ubicadas]
    if faltan:
        raise ArchivoInvalido(f"Faltan columnas {faltan}. El archivo trae: {encabezado}")
    return ubicadas

MESES = {
    "ene": 1, "enero": 1, "jan": 1, "january": 1,
    "feb": 2, "febrero": 2, "february": 2,
    "mar": 3, "marzo": 3, "march": 3,
    "abr": 4, "abril": 4, "apr": 4, "april": 4,
    "may": 5, "mayo": 5,
    "jun": 6, "junio": 6, "june": 6,
    "jul": 7, "julio": 7, "july": 7,
    "ago": 8, "agosto": 8, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "set": 9, "septiembre": 9, "setiembre": 9, "september": 9,
    "oct": 10, "octubre": 10, "october": 10,
    "nov": 11, "noviembre": 11, "november": 11,
    "dic": 12, "diciembre": 12, "dec": 12, "december": 12,
}

def leer_fecha(valor: str) -> Optional[date]:
    """
    '1/01/2021' · '2014-03-01' · 'ene-22' · 'ene-2022' · 'enero 2022' · 'sept/22' · 'Jan-22'
    Siempre devuelve el primer día del mes: el precio es mensual.
    """
    valor = valor.strip()
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%m/%Y", "%Y-%m"):
        try:
            return datetime.strptime(valor[:10], formato).date().replace(day=1)
        except ValueError:
            continue
    coincidencia = re.fullmatch(r"([a-z]+)\.?[\s\-/.]*(?:de\s+)?(\d{2}|\d{4})", normalizar(valor))
    if coincidencia and coincidencia.group(1) in MESES:
        anio = int(coincidencia.group(2))
        if anio < 100:
            anio += 2000
        if 2000 <= anio <= 2100:
            return date(anio, MESES[coincidencia.group(1)], 1)
    return None

def leer_precio(valor: str) -> Optional[float]:
    """'1260' · '1.260' · '1,260.5' · '1260,5' · '$ 1.260'"""
    v = re.sub(r"[^\d,.\-]", "", valor or "")
    if not v:
        return None
    if "," in v and "." in v:
        v = v.replace(".", "").replace(",", ".") if v.rfind(",") > v.rfind(".") else v.replace(",", "")
    elif "," in v:
        v = v.replace(",", ".") if len(v.split(",")[-1]) != 3 else v.replace(",", "")
    elif v.count(".") == 1 and len(v.split(".")[-1]) == 3:
        v = v.replace(".", "")
    elif v.count(".") > 1:
        v = v.replace(".", "")
    try:
        precio = float(v)
    except ValueError:
        return None
    return precio if precio > 0 else None

def separar_mercado(mercado: str) -> tuple[str, str]:
    """
    'Bogotá, D.C., Corabastos' → ('Bogotá, D.C.', 'Corabastos')
    'Armenia, Mercar'          → ('Armenia', 'Mercar')
    'Santa Marta (Magdalena)'  → ('Santa Marta (Magdalena)', '')
    """
    mercado = " ".join(mercado.split())
    if "," not in mercado:
        return mercado, ""
    ciudad, central = mercado.rsplit(",", 1)
    ciudad, central = ciudad.strip(), central.strip()
    if normalizar(central) in ("d.c.", "dc"):
        return mercado, ""
    return ciudad, central

def leer_archivo(crudo: bytes) -> tuple[list[dict], dict]:
    contenido = leer_texto(crudo)
    primera = contenido.splitlines()[0] if contenido else ""
    separador = ";" if primera.count(";") >= primera.count(",") else ","
    filas = list(csv.reader(io.StringIO(contenido), delimiter=separador))
    if len(filas) < 2:
        raise ArchivoInvalido("El archivo está vacío.")
    col = ubicar_columnas(filas[0])

    grupos: dict[tuple, list[dict]] = defaultdict(list)
    descartadas = 0
    ejemplos: dict[str, list[str]] = defaultdict(list)

    def descartar(motivo: str, valor: str) -> None:
        nonlocal descartadas
        descartadas += 1
        if len(ejemplos[motivo]) < 3 and valor not in ejemplos[motivo]:
            ejemplos[motivo].append(valor)

    for fila in filas[1:]:
        if not any(c.strip() for c in fila):
            continue
        try:
            mes = leer_fecha(fila[col["fecha"]])
            precio = leer_precio(fila[col["precio"]])
            producto = " ".join(fila[col["producto"]].replace("*", " ").split())
            mercado = " ".join(fila[col["mercado"]].split())
        except IndexError:
            descartar("fila incompleta", separador.join(fila)[:60])
            continue
        if not mes:
            descartar("fecha no reconocida", fila[col["fecha"]])
            continue
        if not precio:
            descartar("precio no reconocido o en cero", fila[col["precio"]])
            continue
        if not (producto and mercado):
            descartar("sin producto o mercado", f"{producto} / {mercado}")
            continue
        grupo = fila[col["grupo"]].strip() if "grupo" in col and col["grupo"] < len(fila) else None
        grupos[(mes, normalizar(producto), mercado)].append(
            {"producto": producto, "grupo": grupo, "precio": precio}
        )

    registros = []
    for (mes, producto_norm, mercado), lista in grupos.items():
        ciudad, central = separar_mercado(mercado)
        registros.append({
            "mes": mes.isoformat(),
            "grupo": lista[0]["grupo"],
            "producto": lista[0]["producto"],
            "producto_norm": producto_norm,
            "mercado": mercado,
            "ciudad": ciudad,
            "central": central,
            "precio_kg": round(mean(r["precio"] for r in lista), 2),
            "n_registros": len(lista),
        })

    meses = sorted({r["mes"] for r in registros})
    resumen = {
        "filas_leidas": len(filas) - 1,
        "descartadas": descartadas,
        "motivos_descarte": {motivo: valores for motivo, valores in ejemplos.items()},
        "repetidas_promediadas": sum(len(v) - 1 for v in grupos.values()),
        "registros": len(registros),
        "mes_min": meses[0] if meses else None,
        "mes_max": meses[-1] if meses else None,
    }
    return registros, resumen

def guardar(engine, registros: list[dict], archivo: str) -> dict:
    insertados = actualizados = 0
    consulta = text("""
        INSERT INTO mercado.precios_mensuales
            (mes, grupo, producto, producto_norm, mercado, ciudad, central, precio_kg, n_registros, archivo)
        SELECT x.mes, x.grupo, x.producto, x.producto_norm, x.mercado, x.ciudad, x.central,
               x.precio_kg, x.n_registros, :archivo
        FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(
            mes DATE, grupo TEXT, producto TEXT, producto_norm TEXT, mercado TEXT,
            ciudad TEXT, central TEXT, precio_kg NUMERIC, n_registros INT)
        ON CONFLICT ON CONSTRAINT precios_mensuales_unico DO UPDATE SET
            precio_kg = EXCLUDED.precio_kg,
            n_registros = EXCLUDED.n_registros,
            grupo = EXCLUDED.grupo,
            archivo = EXCLUDED.archivo,
            actualizado_en = now()
        WHERE mercado.precios_mensuales.precio_kg IS DISTINCT FROM EXCLUDED.precio_kg
        RETURNING (xmax = 0);
    """)
    with engine.begin() as conexion:
        for i in range(0, len(registros), TAMANO_LOTE):
            lote = json.dumps(registros[i:i + TAMANO_LOTE], ensure_ascii=False)
            for (insertado,) in conexion.execute(consulta, {"filas": lote, "archivo": archivo}):
                if insertado:
                    insertados += 1
                else:
                    actualizados += 1
    return {"insertados": insertados, "actualizados": actualizados}

def registrar_en_bitacora(engine, estado: str, resumen: dict, error: Optional[str] = None) -> None:
    with engine.begin() as conexion:
        conexion.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                                          registros_validos, insertados, actualizados, fecha_dato_min, fecha_dato_max, error)
            VALUES (:fuente, :estado, now(), :duracion, :leidas, :registros, :insertados, :actualizados,
                    :mes_min, :mes_max, :error);
        """), {
            "fuente": FUENTE, "estado": estado, "duracion": resumen.get("duracion"),
            "leidas": resumen.get("filas_leidas"), "registros": resumen.get("registros"),
            "insertados": resumen.get("insertados"), "actualizados": resumen.get("actualizados"),
            "mes_min": resumen.get("mes_min"), "mes_max": resumen.get("mes_max"), "error": error,
        })

def cargar_contenido(nombre: str, crudo: bytes, engine=None) -> dict:
    """
    Carga un archivo ya leído (del disco o recibido por la API).
    Nunca lanza excepciones por un archivo malo: devuelve estado OK o ERROR con el motivo.
    """
    engine = engine or get_engine()
    inicio = datetime.now()
    try:
        registros, resumen = leer_archivo(crudo)
        if not registros:
            motivos = "; ".join(f"{m}, por ejemplo {v}" for m, v in resumen["motivos_descarte"].items())
            raise ArchivoInvalido(f"Ninguna de las {resumen['filas_leidas']} filas es válida. {motivos}")
        resumen.update(guardar(engine, registros, nombre))
        resumen["duracion"] = round((datetime.now() - inicio).total_seconds(), 1)
        registrar_en_bitacora(engine, "OK", resumen)
        logger.info(
            "%s: %s filas → %s precios (%s nuevos, %s actualizados), %s descartadas, "
            "%s repetidas promediadas, de %s a %s",
            nombre, resumen["filas_leidas"], resumen["registros"], resumen["insertados"],
            resumen["actualizados"], resumen["descartadas"], resumen["repetidas_promediadas"],
            resumen["mes_min"], resumen["mes_max"],
        )
        return {"archivo": nombre, "estado": "OK", **resumen}
    except Exception as exc:
        registrar_en_bitacora(engine, "ERROR", {}, f"{nombre}: {exc}"[:2000])
        logger.error("%s: no se cargó. %s", nombre, exc)
        return {"archivo": nombre, "estado": "ERROR", "error": str(exc)}

def cargar(rutas: list[str], engine=None) -> list[dict]:
    """Uso por consola: carga archivos del disco."""
    return [cargar_contenido(Path(r).name, Path(r).read_bytes(), engine) for r in rutas]

def resumen_por_anio(engine=None) -> list[dict]:
    """Qué años hay cargados en la tabla mensual."""
    engine = engine or get_engine()
    with engine.connect() as conexion:
        filas = conexion.execute(text("""
            SELECT EXTRACT(YEAR FROM mes)::int AS anio, COUNT(*) AS precios,
                   COUNT(DISTINCT EXTRACT(MONTH FROM mes)) AS meses,
                   COUNT(DISTINCT producto_norm) AS productos, COUNT(DISTINCT mercado) AS mercados,
                   MAX(cargado_en) AS ultima_carga
            FROM mercado.precios_mensuales GROUP BY 1 ORDER BY 1;
        """)).fetchall()
    return [dict(f._mapping) for f in filas]

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    from dotenv import load_dotenv
    load_dotenv()
    resultados = cargar(sys.argv[1:])
    for r in resultados:
        print(f"{r['archivo']}: {r['estado']}" + (f" — {r.get('error')}" if r["estado"] == "ERROR" else
              f" — {r['registros']} precios ({r['insertados']} nuevos, {r['actualizados']} actualizados), {r['mes_min']} a {r['mes_max']}"))
    sys.exit(1 if any(r["estado"] == "ERROR" for r in resultados) else 0)
