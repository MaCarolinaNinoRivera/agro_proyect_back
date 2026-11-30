import io
import json
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.core.logger import logger

FUENTE = "SIPSA-A series históricas"
GRUPOS = {"FRUTAS", "TUBERCULOS, RAICES Y PLATANOS", "VERDURAS Y HORTALIZAS", "OTROS GRUPOS"}
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
         "jul": 7, "ago": 8, "sep": 9, "sept": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12}

class ArchivoInvalido(Exception):
    pass

def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).lower()

def interpretar_semana(etiqueta: str, anio_anterior: Optional[int] = None) -> tuple[date, date]:
    """
    Convierte la etiqueta de una semana del DANE en sus fechas de inicio y fin.
    Las etiquetas se escribieron a mano y tienen muchas formas:
      '5-11 ene 2013' · '26-1 feb 2013' · '30 mar - 5 abr 2017' · '23 - 29 oct2025'
      '28 dic 2017 - 3 ene 2018' · '29 dic-4 ene 2023' · '25 abr-1 may' (sin año)
    """
    fichas = re.findall(r"\d+|[a-z]+", _sin_tildes(etiqueta))
    numeros = [(i, int(f)) for i, f in enumerate(fichas) if f.isdigit()]
    meses = [(i, MESES[f]) for i, f in enumerate(fichas) if f in MESES]
    if not meses or len(numeros) < 2:
        raise ValueError(f"Semana no reconocida: '{etiqueta}'")

    i_mes_fin, mes_fin = meses[-1]
    dias = [(i, n) for i, n in numeros if n <= 31]
    anios = [(i, n) for i, n in numeros if n >= 1900]
    i_dia_fin, dia_fin = [d for d in dias if d[0] < i_mes_fin][-1]
    dia_ini = dias[0][1]

    anio_fin = next((n for i, n in anios if i > i_mes_fin), None)
    if anio_fin is None:
        if anio_anterior is None:
            raise ValueError(f"Semana sin año y sin semana anterior para deducirlo: '{etiqueta}'")
        anio_fin = anio_anterior
    meses_ini = [m for i, m in meses if i < i_dia_fin]
    mes_ini = meses_ini[0] if meses_ini else (mes_fin if dia_ini <= dia_fin else (mes_fin - 2) % 12 + 1)
    anio_ini = next((n for i, n in anios if i < i_dia_fin), None)
    if anio_ini is None:
        anio_ini = anio_fin - 1 if mes_ini > mes_fin else anio_fin

    inicio, fin = date(anio_ini, mes_ini, dia_ini), date(anio_fin, mes_fin, dia_fin)
    if not 0 <= (fin - inicio).days <= 13:
        raise ValueError(f"La semana '{etiqueta}' no tiene fechas coherentes ({inicio} a {fin})")
    return inicio, fin

def ajustar_a_la_secuencia(etiqueta: str, inicio: date, fin: date, fin_anterior: Optional[date]) -> tuple[date, date, Optional[str]]:
    """
    La serie es continua: cada semana empieza el día siguiente a la anterior.
    Si una etiqueta no encaja, pero su día y mes de fin coinciden con el que le tocaría,
    el error está solo en el inicio o en el año ('18-18 jul 2018' → 12-18 jul) y se corrige.
    Si el fin tampoco coincide, no se adivina: se respetan las fechas y se avisa.
    """
    if fin_anterior is None or inicio == fin_anterior + timedelta(days=1):
        return inicio, fin, None
    esperado_ini, esperado_fin = fin_anterior + timedelta(days=1), fin_anterior + timedelta(days=7)
    if (fin.day, fin.month) == (esperado_fin.day, esperado_fin.month):
        return esperado_ini, esperado_fin, (
            f"'{etiqueta}' se corrigió a {esperado_ini:%d/%m/%Y}–{esperado_fin:%d/%m/%Y} (no encajaba con la semana anterior)"
        )
    if inicio > fin_anterior + timedelta(days=1):
        return inicio, fin, f"Falta la semana del {esperado_ini:%d/%m/%Y} al {inicio - timedelta(days=1):%d/%m/%Y} (no está en el archivo)"
    return inicio, fin, f"'{etiqueta}' se solapa con la semana anterior ({fin_anterior:%d/%m/%Y}); se dejó como viene"

def ciudad_de_bloque(bloque: str) -> str:
    """'Bogotá, D.C., Corabastos, …' → 'Bogotá, D.C.' · 'Pasto, El Potrerillo' → 'Pasto'."""
    bloque = " ".join(bloque.split())
    if _sin_tildes(bloque).startswith("bogota, d.c."):
        return "Bogotá, D.C."
    return bloque.split(",")[0].strip()

def separar_mercado(mercado: str) -> tuple[str, str]:
    mercado = " ".join(mercado.split())
    if _sin_tildes(mercado).startswith("bogota, d.c.,"):
        return "Bogotá, D.C.", mercado.split(",", 2)[2].strip()
    if "," not in mercado:
        return mercado, ""
    ciudad, central = mercado.split(",", 1)
    return ciudad.strip(), central.strip()

def leer_series(contenido: bytes) -> dict:
    from openpyxl import load_workbook

    libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    hoja_semanal = next((h for h in libro.sheetnames if "semanal" in _sin_tildes(h)), None)
    hoja_mensual = next((h for h in libro.sheetnames if "mensual" in _sin_tildes(h)), None)
    if not hoja_semanal and not hoja_mensual:
        raise ArchivoInvalido(f"No se encontraron las hojas 'Serie semanal' ni 'Serie mensual'. Hojas: {libro.sheetnames}")

    resultado = {"semanal": [], "mensual": [], "avisos": []}

    if hoja_semanal:
        filas = list(libro[hoja_semanal].iter_rows(values_only=True))
        i_enc = next(i for i, f in enumerate(filas) if f and str(f[0] or "").strip().upper() == "CIUDAD")
        etiquetas = [str(c).strip() if c else None for c in filas[i_enc][2:]]
        semanas, anio_previo, fin_previo = [], None, None
        for etiqueta in etiquetas:
            if not etiqueta:
                semanas.append(None)
                continue
            inicio, fin = interpretar_semana(etiqueta, anio_previo)
            inicio, fin, aviso = ajustar_a_la_secuencia(etiqueta, inicio, fin, fin_previo)
            if aviso:
                resultado["avisos"].append(aviso)
            if (fin - inicio).days != 6:
                resultado["avisos"].append(f"'{etiqueta}' dura {(fin - inicio).days + 1} días")
            semanas.append((inicio, fin, etiqueta))
            anio_previo, fin_previo = fin.year, fin

        bloque = None
        for f in filas[i_enc + 1:]:
            primera, grupo = (str(f[0]).strip() if f[0] else None), (str(f[1]).strip().upper() if len(f) > 1 and f[1] else None)
            if primera and primera.upper() not in GRUPOS:
                bloque = " ".join(primera.split())
            if not grupo or grupo not in GRUPOS or bloque is None or bloque.upper() == "TOTAL":
                continue
            for semana, valor in zip(semanas, f[2:]):
                if semana and isinstance(valor, (int, float)):
                    resultado["semanal"].append({
                        "semana_inicio": semana[0].isoformat(), "semana_fin": semana[1].isoformat(),
                        "etiqueta": semana[2], "bloque": bloque, "ciudad": ciudad_de_bloque(bloque),
                        "grupo": grupo, "toneladas": round(float(valor), 3),
                    })

    if hoja_mensual:
        filas = list(libro[hoja_mensual].iter_rows(values_only=True))
        i_enc = next(i for i, f in enumerate(filas) if f and str(f[0] or "").strip().lower() == "fecha")
        encabezado = filas[i_enc]
        columnas = [(j, " ".join(str(c).split())) for j, c in enumerate(encabezado)
                    if j > 0 and c and not re.search(r"total|variaci|empalme", _sin_tildes(str(c)))]
        for f in filas[i_enc + 1:]:
            if not isinstance(f[0], (datetime, date)):
                continue
            mes = date(f[0].year, f[0].month, 1)
            for j, mercado in columnas:
                valor = f[j] if j < len(f) else None
                if isinstance(valor, (int, float)):
                    ciudad, central = separar_mercado(mercado)
                    resultado["mensual"].append({
                        "mes": mes.isoformat(), "mercado": mercado, "ciudad": ciudad,
                        "central": central, "toneladas": round(float(valor), 3),
                    })
    return resultado

def _upsert(conexion, tabla: str, columnas: list[str], tipos: str, unico: str, filas: list[dict], archivo: str) -> dict:
    nuevos = cambiados = 0
    consulta = text(f"""
        INSERT INTO {tabla} ({', '.join(columnas)}, archivo)
        SELECT {', '.join('x.' + c for c in columnas)}, :archivo
        FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x({tipos})
        ON CONFLICT ON CONSTRAINT {unico} DO UPDATE SET
            toneladas = EXCLUDED.toneladas, archivo = EXCLUDED.archivo, actualizado_en = now()
        WHERE {tabla}.toneladas IS DISTINCT FROM EXCLUDED.toneladas
        RETURNING (xmax = 0);
    """)
    for i in range(0, len(filas), 5000):
        for (nuevo,) in conexion.execute(consulta, {"filas": json.dumps(filas[i:i + 5000], ensure_ascii=False), "archivo": archivo}):
            nuevos += nuevo
            cambiados += not nuevo
    return {"insertados": nuevos, "actualizados": cambiados}

def cargar_contenido(nombre: str, contenido: bytes, engine=None) -> dict:
    """Carga el archivo (del disco o recibido por la API). Todo o nada; queda en la bitácora."""
    engine = engine or get_engine()
    inicio = datetime.now()
    try:
        series = leer_series(contenido)
        if not series["semanal"] and not series["mensual"]:
            raise ArchivoInvalido("El archivo no tiene datos de abastecimiento reconocibles.")
        with engine.begin() as conexion:
            semanal = _upsert(conexion, "mercado.abastecimiento_semanal",
                              ["semana_inicio", "semana_fin", "etiqueta", "bloque", "ciudad", "grupo", "toneladas"],
                              "semana_inicio DATE, semana_fin DATE, etiqueta TEXT, bloque TEXT, ciudad TEXT, grupo TEXT, toneladas NUMERIC",
                              "abastecimiento_semanal_unico", series["semanal"], nombre)
            mensual = _upsert(conexion, "mercado.abastecimiento_mensual",
                              ["mes", "mercado", "ciudad", "central", "toneladas"],
                              "mes DATE, mercado TEXT, ciudad TEXT, central TEXT, toneladas NUMERIC",
                              "abastecimiento_mensual_unico", series["mensual"], nombre)
        semanas = sorted({s["semana_inicio"] for s in series["semanal"]})
        meses = sorted({m["mes"] for m in series["mensual"]})
        resumen = {
            "archivo": nombre, "estado": "OK",
            "semanal": {"valores": len(series["semanal"]), "semanas": len(semanas),
                        "desde": semanas[0] if semanas else None, "hasta": semanas[-1] if semanas else None,
                        "ciudades": len({s["ciudad"] for s in series["semanal"]}), **semanal},
            "mensual": {"valores": len(series["mensual"]), "meses": len(meses),
                        "desde": meses[0] if meses else None, "hasta": meses[-1] if meses else None,
                        "mercados": len({m["mercado"] for m in series["mensual"]}), **mensual},
            "avisos": series["avisos"],
            "duracion": round((datetime.now() - inicio).total_seconds(), 1),
        }
        _bitacora(engine, "OK", resumen)
        logger.info("Abastecimiento cargado: %s valores semanales, %s mensuales", len(series["semanal"]), len(series["mensual"]))
        return resumen
    except Exception as exc:
        _bitacora(engine, "ERROR", {}, f"{nombre}: {exc}"[:2000])
        logger.error("%s: no se cargó. %s", nombre, exc)
        return {"archivo": nombre, "estado": "ERROR", "error": str(exc)}

def _bitacora(engine, estado: str, resumen: dict, error: Optional[str] = None) -> None:
    s = resumen.get("semanal", {})
    with engine.begin() as conexion:
        conexion.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                                          registros_validos, insertados, actualizados, fecha_dato_min, fecha_dato_max, error)
            VALUES (:fuente, :estado, now(), :duracion, :total, :total, :insertados, :actualizados, :desde, :hasta, :error);
        """), {
            "fuente": FUENTE, "estado": estado, "duracion": resumen.get("duracion"),
            "total": (s.get("valores") or 0) + (resumen.get("mensual", {}).get("valores") or 0) if resumen else None,
            "insertados": (s.get("insertados") or 0) + (resumen.get("mensual", {}).get("insertados") or 0) if resumen else None,
            "actualizados": (s.get("actualizados") or 0) + (resumen.get("mensual", {}).get("actualizados") or 0) if resumen else None,
            "desde": s.get("desde"), "hasta": s.get("hasta"), "error": error,
        })

def resumen_abastecimiento(engine=None) -> dict:
    engine = engine or get_engine()
    with engine.connect() as conexion:
        sem = conexion.execute(text("""
            SELECT MIN(semana_inicio), MAX(semana_fin), COUNT(DISTINCT semana_inicio), COUNT(DISTINCT ciudad), COUNT(*)
            FROM mercado.abastecimiento_semanal;""")).one()
        men = conexion.execute(text("""
            SELECT MIN(mes), MAX(mes), COUNT(DISTINCT mes), COUNT(DISTINCT mercado), COUNT(*)
            FROM mercado.abastecimiento_mensual;""")).one()
    return {
        "semanal": {"desde": sem[0], "hasta": sem[1], "semanas": sem[2], "ciudades": sem[3], "valores": sem[4]},
        "mensual": {"desde": men[0], "hasta": men[1], "meses": men[2], "mercados": men[3], "valores": men[4]},
    }

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    from dotenv import load_dotenv
    load_dotenv()
    with open(sys.argv[1], "rb") as archivo:
        r = cargar_contenido(sys.argv[1].split("/")[-1], archivo.read())
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    sys.exit(0 if r["estado"] == "OK" else 1)
