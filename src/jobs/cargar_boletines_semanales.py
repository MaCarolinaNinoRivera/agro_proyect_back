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

import pandas as pd
from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.core.logger import logger
from src.jobs.cargar_sipsa_mensual import leer_precio, normalizar, separar_mercado
from src.jobs.mercados import Canonizador

FUENTE = "BOLETIN_SEMANAL"
GRUPOS_HOJA = {"1.1": "VERDURAS Y HORTALIZAS", "1.2": "FRUTAS FRESCAS", "1.3": "TUBERCULOS, RAICES Y PLATANOS",
               "1.4": "GRANOS Y CEREALES", "1.5": "HUEVOS Y LACTEOS", "1.6": "CARNES", "1.7": "PESCADOS",
               "1.8": "PRODUCTOS PROCESADOS"}
GRUPOS_TEXTO = {"verduras": "VERDURAS Y HORTALIZAS", "frutas": "FRUTAS FRESCAS", "tuberculos": "TUBERCULOS, RAICES Y PLATANOS",
                "granos": "GRANOS Y CEREALES", "huevos": "HUEVOS Y LACTEOS", "carnes": "CARNES", "pescados": "PESCADOS",
                "procesados": "PRODUCTOS PROCESADOS"}
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "set": 9,
         "oct": 10, "nov": 11, "dic": 12}

class FormatoNoReconocido(Exception):
    pass

def _sin_tildes(t) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(t)) if not unicodedata.combining(c)).lower()

def fechas_del_titulo(titulo: str) -> Optional[tuple[date, date]]:
    """'Boletín semanal … - 9 al 15 de septiembre de 2023' · '30 de diciembre de 2022 al 6 de enero de 2023'"""
    t = " ".join(_sin_tildes(titulo).split())
    m = re.search(r"(\d{1,2})(?:\s+de\s+([a-z]+))?(?:\s+de\s+(\d{4}))?\s+al\s+(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", t)
    if not m:
        return None
    d1, m1, a1, d2, m2, a2 = m.groups()
    mes2 = MESES.get(m2[:3]); mes1 = MESES.get((m1 or m2)[:3])
    if not mes1 or not mes2:
        return None
    anio2 = int(a2)
    anio1 = int(a1) if a1 else (anio2 - 1 if mes1 > mes2 else anio2)
    return date(anio1, mes1, int(d1)), date(anio2, mes2, int(d2))

def fechas_del_nombre(nombre: str) -> Optional[tuple[date, date]]:
    """'Sem_19nov_25nov_2016' · 'Sem_13nov_2021__19nov_2021' · 'anex-SIPSASemanal-09sep-15sep-2023'"""
    t = _sin_tildes(nombre)
    dias = re.findall(r"(\d{1,2})([a-z]{3})", t)
    anios = [int(a) for a in re.findall(r"(20\d{2})", t)]
    if len(dias) < 2 or not anios or dias[0][1] not in MESES or dias[1][1] not in MESES:
        return None
    (d1, m1), (d2, m2) = dias[0], dias[1]
    anio2 = anios[-1]
    anio1 = anios[0] if len(anios) > 1 else (anio2 - 1 if MESES[m1] > MESES[m2] else anio2)
    return date(anio1, MESES[m1], int(d1)), date(anio2, MESES[m2], int(d2))

def _fila(producto, mercado, minimo, maximo, medio, tendencia, grupo) -> Optional[dict]:
    producto, mercado = " ".join(str(producto).replace("*", " ").split()), " ".join(str(mercado).split())
    medio = leer_precio(str(medio)) if pd.notna(medio) else None
    if not producto or not mercado or not medio:
        return None
    ciudad, central = separar_mercado(mercado)
    return {"producto": producto, "producto_norm": normalizar(producto), "mercado": mercado,
            "mercado_norm": normalizar(mercado), "ciudad": ciudad,
            "central": central, "grupo": grupo, "precio_medio": medio,
            "precio_minimo": leer_precio(str(minimo)) if pd.notna(minimo) else None,
            "precio_maximo": leer_precio(str(maximo)) if pd.notna(maximo) else None,
            "tendencia": str(tendencia).strip()[:5] if pd.notna(tendencia) else None}

def _buscar_titulo(d: pd.DataFrame) -> Optional[str]:
    return next((str(v) for v in d.stack().values if " al " in str(v) and re.search(r"\d{4}", str(v))), None)

def _columnas(encabezado) -> Optional[dict]:
    """
    Posición de cada columna según su NOMBRE en el encabezado, estén donde estén. Hay boletines con el
    producto en la primera columna y otros con 'Grupo, Producto, Mercado mayorista, …' (mayo de 2018).
    'Producto' debe ser exacto: así no se confunde con el 'Productos y mercados' de los boletines anidados.
    """
    nombres = [_sin_tildes(str(x)).strip().lower() if pd.notna(x) else "" for x in encabezado]
    buscar = lambda *claves: next((k for k, n in enumerate(nombres) if any(n.startswith(c) for c in claves)), None)
    producto = next((k for k, n in enumerate(nombres) if n == "producto"), None)
    medio = buscar("precio medio")
    if producto is None:
        return None
    mercado = buscar("mercado")
    mercado = producto + 1 if mercado is None else mercado
    minimo, maximo = buscar("precio minimo"), buscar("precio maximo")
    return {"producto": producto, "mercado": mercado,
            "minimo": mercado + 1 if minimo is None else minimo,
            "maximo": mercado + 2 if maximo is None else maximo,
            "medio": mercado + 3 if medio is None else medio,
            "tendencia": buscar("tendencia") if buscar("tendencia") is not None else mercado + 4}

def _leer_tabla(d: pd.DataFrame, grupo: Optional[str]) -> Optional[list[dict]]:
    """Una fila por producto y mercado, bajo un encabezado con 'Producto'. None si la hoja no es así."""
    encabezado = next((k for k in d.index[:30] if _columnas(d.loc[k].values) is not None), None)
    if encabezado is None:
        return None
    c = _columnas(d.loc[encabezado].values)
    ancho = d.shape[1]
    valor = lambda r, k: r[k] if k is not None and k < ancho else None
    filas = []
    for r in d.loc[encabezado + 1:].itertuples(index=False):
        producto, mercado = valor(r, c["producto"]), valor(r, c["mercado"])
        if pd.isna(producto) or pd.isna(mercado) or str(producto).strip().lower() in ("producto", "precio mínimo"):
            continue
        f = _fila(producto, mercado, valor(r, c["minimo"]), valor(r, c["maximo"]), valor(r, c["medio"]),
                  valor(r, c["tendencia"]), grupo)
        if f:
            filas.append(f)
    return filas

def _leer_anidado(d: pd.DataFrame, grupo: Optional[str]) -> list[dict]:
    """El producto como título y sus mercados debajo; 'Cuadro N' indica el grupo."""
    filas, producto = [], None
    for r in d.itertuples(index=False):
        a = r[0]
        if pd.isna(a) or len(r) < 4:
            continue
        a = str(a).strip()
        if a.lower().startswith("cuadro"):
            grupo = next((g for k, g in GRUPOS_TEXTO.items() if k in _sin_tildes(a)), grupo)
            producto = None
            continue
        if a.lower().startswith(("productos y mercados", "fuente", "*", "nota")):
            continue
        if all(pd.isna(x) for x in r[1:5]):
            producto = a     
            continue
        if producto:
            f = _fila(producto, a, r[1], r[2], r[3], r[4] if len(r) > 4 else None, grupo)
            if f:
                filas.append(f)
    return filas


def _grupo_de_hoja(nombre: str) -> Optional[str]:
    """'1.1' → VERDURAS…; 'Verduras_Hortalizas' → VERDURAS…; 'Tubérculos' → TUBERCULOS…"""
    if nombre.strip() in GRUPOS_HOJA:
        return GRUPOS_HOJA[nombre.strip()]
    n = _sin_tildes(nombre)
    return next((g for k, g in GRUPOS_TEXTO.items() if k in n), None)

def leer_anexo(contenido: bytes, nombre: str) -> tuple[list[dict], Optional[str]]:
    """
    Devuelve (filas, título con las fechas si el archivo lo trae). Formatos conocidos:
      · hojas por grupo con     # una fila con solo texto: el nombre del producto número ('1.1' a '1.8') o con nombre ('Verduras_Hortalizas', 'Frutas'…),
        cada una como tabla (una fila por producto y mercado) o anidada (producto y mercados debajo);
      · una sola hoja anidada con 'Cuadro N' por grupo (2016 y anteriores).
    """
    libro = pd.ExcelFile(io.BytesIO(contenido))
    hojas_grupo = [(h, _grupo_de_hoja(h)) for h in libro.sheet_names if _grupo_de_hoja(h)]
    filas, titulo = [], None

    if hojas_grupo:
        for h, grupo in hojas_grupo:
            d = pd.read_excel(libro, sheet_name=h, header=None)
            titulo = titulo or _buscar_titulo(d)
            tabla = _leer_tabla(d, grupo)
            filas += tabla if tabla is not None else _leer_anidado(d, grupo)
    else:
        d = pd.read_excel(libro, sheet_name=0, header=None)
        if not d[0].astype(str).str.contains("Productos y mercados", case=False).any():
            raise FormatoNoReconocido(f"Formato desconocido. Hojas: {libro.sheet_names}")
        titulo = _buscar_titulo(d)
        filas = _leer_anidado(d, None)
    if not filas:
        raise FormatoNoReconocido(f"El archivo no tiene filas de precios reconocibles. Hojas: {libro.sheet_names}")
    return filas, titulo

def guardar(conexion, filas: list[dict], inicio: date, fin: date, archivo: str, canon: Optional[Canonizador] = None) -> dict:
    if canon:
        filas = [canon.aplicar(f) for f in filas]
    grupos = defaultdict(list)
    for f in filas:
        grupos[(f["producto_norm"], f["mercado_norm"])].append(f)
    unicas = []
    for lista in grupos.values():
        f = dict(lista[0])
        if len(lista) > 1:
            f["precio_medio"] = round(mean(x["precio_medio"] for x in lista), 2)
        unicas.append({**f, "semana_inicio": inicio.isoformat(), "semana_fin": fin.isoformat()})
    nuevos = cambiados = 0
    consulta = text("""
        INSERT INTO mercado.precios_semanales_central (semana_inicio, semana_fin, grupo, producto, producto_norm,
            mercado, mercado_norm, ciudad, central, precio_minimo, precio_maximo, precio_medio, tendencia, fuente, archivo)
        SELECT x.semana_inicio, x.semana_fin, x.grupo, x.producto, x.producto_norm, x.mercado, x.mercado_norm, x.ciudad, x.central,
               x.precio_minimo, x.precio_maximo, x.precio_medio, x.tendencia, :fuente, :archivo
        FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(semana_inicio DATE, semana_fin DATE, grupo TEXT,
            producto TEXT, producto_norm TEXT, mercado TEXT, mercado_norm TEXT, ciudad TEXT, central TEXT, precio_minimo NUMERIC,
            precio_maximo NUMERIC, precio_medio NUMERIC, tendencia TEXT)
        ON CONFLICT ON CONSTRAINT precios_semanales_central_unico DO UPDATE SET
            precio_minimo = EXCLUDED.precio_minimo, precio_maximo = EXCLUDED.precio_maximo,
            precio_medio = EXCLUDED.precio_medio, tendencia = EXCLUDED.tendencia, semana_fin = EXCLUDED.semana_fin,
            grupo = COALESCE(EXCLUDED.grupo, mercado.precios_semanales_central.grupo),
            archivo = EXCLUDED.archivo, actualizado_en = now()
        -- Solo corrige filas de su misma fuente: no pisa lo que vino del servicio del DANE
        WHERE mercado.precios_semanales_central.fuente = EXCLUDED.fuente
          AND mercado.precios_semanales_central.precio_medio IS DISTINCT FROM EXCLUDED.precio_medio
        RETURNING (xmax = 0)
    """)
    for (nuevo,) in conexion.execute(consulta, {"filas": json.dumps(unicas, default=str), "fuente": FUENTE, "archivo": archivo}):
        nuevos += nuevo
        cambiados += not nuevo
    return {"filas": len(unicas), "insertados": nuevos, "actualizados": cambiados}

def cargar_archivo(engine, ruta: Path, fechas: Optional[tuple[date, date]] = None, url: Optional[str] = None,
                   anio_pagina: Optional[int] = None, canon: Optional[Canonizador] = None) -> dict:
    try:
        filas, titulo = leer_anexo(ruta.read_bytes(), ruta.name)
        fechas = fechas or (titulo and fechas_del_titulo(titulo)) or fechas_del_nombre(ruta.stem)
        if not fechas:
            raise FormatoNoReconocido("No se encontraron las fechas de la semana (ni en la lista, ni en el título, ni en el nombre).")
        inicio, fin = fechas
        if not 0 <= (fin - inicio).days <= 13:
            raise FormatoNoReconocido(f"Fechas incoherentes: {inicio} a {fin}")
        with engine.begin() as c:
            r = guardar(c, filas, inicio, fin, ruta.name, canon)
            _registrar(c, url or _url_de_la_semana(c, inicio, fin) or ruta.name, anio_pagina or inicio.year, inicio, fin,
                       ruta.name, "CARGADO", r["filas"], None)
        dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        aviso = None if inicio.isoweekday() == 6 and (fin - inicio).days == 6 else \
            f"semana irregular ({(fin - inicio).days + 1} días, empieza un {dias[inicio.weekday()]})"
        return {"archivo": ruta.name, "estado": "OK", "semana": f"{inicio} a {fin}", "aviso": aviso, **r}
    except Exception as exc:
        with engine.begin() as c:
            f0 = fechas or (None, None)
            if f0[0]:
                _registrar(c, url or ruta.name, anio_pagina or f0[0].year, f0[0], f0[1], ruta.name, "ERROR", None, str(exc)[:500])
        return {"archivo": ruta.name, "estado": "ERROR", "error": str(exc)}

def _url_de_la_semana(c, inicio: date, fin: date) -> Optional[str]:
    """
    Un anexo subido a mano no trae su enlace. Si esa semana ya está registrada (por ejemplo, la descarga
    automática que falló), se reutiliza su registro: así la fila con error pasa a CARGADO, sin duplicarse.
    """
    return c.execute(text("""
        SELECT url FROM mercado.boletines_semanales WHERE semana_inicio = :i AND semana_fin = :f
        ORDER BY (estado = 'ERROR') DESC, actualizado_en DESC LIMIT 1
    """), {"i": inicio, "f": fin}).scalar()

def _registrar(c, url, anio, inicio, fin, archivo, estado, filas, error):
    c.execute(text("""
        INSERT INTO mercado.boletines_semanales (anio_pagina, semana_inicio, semana_fin, url, archivo, estado, filas, error)
        VALUES (:anio, :inicio, :fin, :url, :archivo, :estado, :filas, :error)
        ON CONFLICT (url) DO UPDATE SET estado = EXCLUDED.estado, filas = EXCLUDED.filas, error = EXCLUDED.error,
            semana_inicio = EXCLUDED.semana_inicio, semana_fin = EXCLUDED.semana_fin, actualizado_en = now()
    """), {"anio": anio, "inicio": inicio, "fin": fin, "url": url, "archivo": archivo, "estado": estado,
           "filas": filas, "error": error})

def cargar(rutas: list[str], engine=None, solo_urls: Optional[set] = None) -> list[dict]:
    """
    Una carpeta del descargador (usa manifiesto.csv) o archivos sueltos.
    solo_urls: de la carpeta, cargar solo esos anexos (por ejemplo, los recién descargados).
    """
    engine = engine or get_engine()
    inicio_total = datetime.now()
    trabajos = []
    for r in map(Path, rutas):
        manifiesto = r / "manifiesto.csv"
        if r.is_dir() and manifiesto.exists():
            with manifiesto.open(encoding="utf-8") as f:
                for fila in csv.DictReader(f):
                    if solo_urls is not None and fila["url"] not in solo_urls:
                        continue
                    if fila["estado"] in ("DESCARGADO", "CARGADO") and fila["archivo"] and (r / fila["archivo"]).exists():
                        trabajos.append((r / fila["archivo"], (date.fromisoformat(fila["semana_inicio"]),
                                         date.fromisoformat(fila["semana_fin"])), fila["url"], int(fila["anio_pagina"])))
        elif r.is_dir():
            trabajos += [(p, None, None, None) for p in sorted(r.rglob("*.xls*"))]
        else:
            trabajos.append((r, None, None, None))
    if not trabajos:
        return []
    canon = Canonizador(engine)
    resultados = [cargar_archivo(engine, *t, canon=canon) for t in trabajos]
    ok = [x for x in resultados if x["estado"] == "OK"]
    semanas = sorted(x["semana"] for x in ok)
    with engine.begin() as c:
        c.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                registros_validos, insertados, actualizados, fecha_dato_min, fecha_dato_max, error)
            VALUES ('SIPSA-P boletín semanal', :estado, now(), :dur, :archivos, :filas, :ins, :act, :desde, :hasta, :error)
        """), {"estado": "OK" if ok else "ERROR", "dur": (datetime.now() - inicio_total).total_seconds(),
               "archivos": len(resultados), "filas": sum(x["filas"] for x in ok),
               "ins": sum(x["insertados"] for x in ok), "act": sum(x["actualizados"] for x in ok),
               "desde": semanas[0][:10] if semanas else None, "hasta": semanas[-1][:10] if semanas else None,
               "error": f"{len(resultados) - len(ok)} archivos con error" if len(ok) < len(resultados) else None})
    logger.info("Boletines semanales: %s de %s archivos cargados", len(ok), len(resultados))
    return resultados

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    from dotenv import load_dotenv
    load_dotenv()
    res = cargar(sys.argv[1:])
    for x in res:
        if x["estado"] != "OK" or x.get("aviso"):
            print(f"{x['archivo']}: {x['estado']} — {x.get('error') or x.get('aviso')}")
    ok = [x for x in res if x["estado"] == "OK"]
    print(f"\n{len(ok)} de {len(res)} archivos cargados · {sum(x['filas'] for x in ok):,} precios "
          f"({sum(x['insertados'] for x in ok):,} nuevos, {sum(x['actualizados'] for x in ok):,} actualizados)")
    sys.exit(0 if len(ok) == len(res) else 1)
