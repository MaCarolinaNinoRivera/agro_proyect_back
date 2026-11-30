import html
import json
import re
import sys
import urllib.request
from datetime import date
from typing import Optional

from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine
from src.core.logger import logger
from src.core.settings import get_config

_config = get_config()

URL_ONI = get_config().ONI_URL
FUENTE = "NOAA CPC ONI v6"
TRIMESTRES = ["DJF", "JFM", "FMA", "MAM", "AMJ", "MJJ", "JJA", "JAS", "ASO", "SON", "OND", "NDJ"]

class OniInvalido(Exception):
    pass

def _limpiar_html(contenido: str) -> str:
    """Quita etiquetas: deja una línea por fila de la tabla y tabuladores entre celdas."""
    contenido = re.sub(r"(?is)<(script|style).*?</\1>", " ", contenido)
    contenido = re.sub(r"(?i)</tr\s*>", "\n", contenido)
    contenido = re.sub(r"(?i)</t[dh]\s*>", "\t", contenido)
    contenido = re.sub(r"<[^>]+>", " ", contenido)
    return html.unescape(contenido)

def parsear_oni(contenido: str) -> list[dict]:
    """Devuelve [{anio, trimestre, mes, valor}] a partir de la tabla de la NOAA."""
    if "<" in contenido and ">" in contenido:
        contenido = _limpiar_html(contenido)

    formato_texto: dict[tuple, float] = {}
    formato_tabla: dict[tuple, float] = {}
    for linea in contenido.splitlines():
        m = re.fullmatch(r"\s*([A-Z]{3})[ \t]+(\d{4})[ \t]+(-?\d+\.\d+)[ \t]+(-?\d+\.\d+)\s*", linea)
        if m and m.group(1) in TRIMESTRES:
            formato_texto[(int(m.group(2)), m.group(1))] = float(m.group(4))
            continue
        partes = linea.split()
        if len(partes) >= 2 and re.fullmatch(r"(19|20)\d{2}", partes[0]):
            valores = [p for p in partes[1:] if re.fullmatch(r"-?\d+(\.\d+)?", p)]
            if len(valores) == len(partes) - 1:
                for t, v in zip(TRIMESTRES, valores[:12]):
                    formato_tabla[(int(partes[0]), t)] = float(v)
    filas = formato_texto if len(formato_texto) >= len(formato_tabla) else formato_tabla

    if not filas:
        raise OniInvalido("No se encontró la tabla del ONI en el contenido recibido.")

    registros = []
    for (anio, t), valor in sorted(filas.items(), key=lambda x: (x[0][0], TRIMESTRES.index(x[0][1]))):
        if not -5 <= valor <= 5:
            raise OniInvalido(f"Valor fuera de rango en {t} {anio}: {valor}")
        registros.append({
            "anio": anio,
            "trimestre": t,
            "mes": date(anio, TRIMESTRES.index(t) + 1, 1).isoformat(),  # mes central
            "valor": valor,
        })
    return registros

def descargar_oni(url: str = URL_ONI, timeout: int = 30) -> str:
    peticion = urllib.request.Request(url, headers={"User-Agent": "AgroInventory/1.0 (+datos ENSO)"})
    with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
        return respuesta.read().decode("utf-8", errors="replace")

def guardar_oni(registros: list[dict], engine=None) -> dict:
    engine = engine or get_engine()
    consulta = text("""
        INSERT INTO mercado.oni (anio, trimestre, mes, valor)
        SELECT x.anio, x.trimestre, x.mes, x.valor
        FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(anio INT, trimestre TEXT, mes DATE, valor NUMERIC)
        ON CONFLICT (anio, trimestre) DO UPDATE SET valor = EXCLUDED.valor, actualizado_en = now()
        WHERE mercado.oni.valor IS DISTINCT FROM EXCLUDED.valor
        RETURNING (xmax = 0);
    """)
    insertados = actualizados = 0
    with engine.begin() as conexion:
        for (nuevo,) in conexion.execute(consulta, {"filas": json.dumps(registros)}):
            if nuevo:
                insertados += 1
            else:
                actualizados += 1
    return {"insertados": insertados, "actualizados": actualizados}

def cargar_oni(contenido: Optional[str] = None, engine=None) -> dict:
    """Descarga (si no se da el contenido), interpreta y guarda. Deja constancia en la bitácora."""
    engine = engine or get_engine()
    try:
        contenido = contenido if contenido is not None else descargar_oni()
        registros = parsear_oni(contenido)
        resultado = guardar_oni(registros, engine)
        resumen = {
            "estado": "OK",
            "valores": len(registros),
            "desde": f"{registros[0]['trimestre']} {registros[0]['anio']}",
            "hasta": f"{registros[-1]['trimestre']} {registros[-1]['anio']}",
            "ultimo_valor": registros[-1]["valor"],
            **resultado,
        }
        _bitacora(engine, "OK", len(registros), resultado, registros[0]["mes"], registros[-1]["mes"])
        logger.info("ONI cargado: %s valores (%s nuevos, %s corregidos), hasta %s", len(registros),
                    resultado["insertados"], resultado["actualizados"], resumen["hasta"])
        return resumen
    except Exception as exc:
        _bitacora(engine, "ERROR", None, {}, None, None, str(exc)[:2000])
        logger.error("No se pudo cargar el ONI: %s", exc)
        return {"estado": "ERROR", "error": str(exc)}

def _bitacora(engine, estado, valores, resultado, desde, hasta, error=None):
    with engine.begin() as conexion:
        conexion.execute(text("""
            INSERT INTO mercado.ingestas (fuente, estado, terminada_en, duracion_segundos, registros_recibidos,
                                          registros_validos, insertados, actualizados, fecha_dato_min, fecha_dato_max, error)
            VALUES (:fuente, :estado, now(), 0, :valores, :valores, :insertados, :actualizados, :desde, :hasta, :error);
        """), {"fuente": FUENTE, "estado": estado, "valores": valores, "insertados": resultado.get("insertados"),
               "actualizados": resultado.get("actualizados"), "desde": desde, "hasta": hasta, "error": error})

def ultima_carga_exitosa(engine=None):
    engine = engine or get_engine()
    with engine.connect() as conexion:
        return conexion.execute(text(
            "SELECT MAX(terminada_en) FROM mercado.ingestas WHERE fuente = :f AND estado = 'OK';"), {"f": FUENTE}).scalar()

def consultar_oni(desde: Optional[date] = None, engine=None) -> list[dict]:
    engine = engine or get_engine()
    with engine.connect() as conexion:
        filas = conexion.execute(text("""
            SELECT mes, oni, condicion, episodio, intensidad FROM mercado.oni_mensual
            WHERE (CAST(:desde AS date) IS NULL OR mes >= :desde) ORDER BY mes;
        """), {"desde": desde}).fetchall()
    return [dict(f._mapping) for f in filas]

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    contenido = None
    if "--archivo" in sys.argv:
        ruta = sys.argv[sys.argv.index("--archivo") + 1]
        contenido = open(ruta, encoding="utf-8", errors="replace").read()
    r = cargar_oni(contenido)
    print(r)
    sys.exit(0 if r["estado"] == "OK" else 1)
