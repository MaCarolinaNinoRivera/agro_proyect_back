import argparse
import csv
import html
import re
import time
import unicodedata
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin
from src.core.settings import get_config

_config = get_config()

URL_ANIO = get_config().BOLETINES_URL_ANIO
CABECERAS = {"User-Agent": "AgroInventory/1.0 (proyecto Banco Contactar; descarga de anexos SIPSA)"}
PAUSA_SEGUNDOS = 3
COLUMNAS = ["anio_pagina", "semana_inicio", "semana_fin", "url", "archivo", "estado", "error"]
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}

RANGO = re.compile(
    r"(\d{1,2})\s*(?:de\s+)?(?:([a-z]+)\s*)?(?:(?:de|del)\s+)?(\d{4})?"
    r"\s*(?:-|–|—|\bal\b)\s*"
    r"(\d{1,2})\s*(?:de\s+)?([a-z]+)\s*(?:(?:de|del)\s+)?(\d{4})"
)

def interpretar_rango(texto: str) -> Optional[tuple[date, date, Optional[str]]]:
    """
    Devuelve (inicio, fin, aviso). Si el rango no tiene sentido pero el fin sí, y el inicio
    coincide con el de una semana normal, se corrige (p. ej. '7 de septiembre - 13 de octubre de 2017').
    """
    for m in RANGO.finditer(texto):
        d1, m1, a1, d2, m2, a2 = m.groups()
        if m2 not in MESES or (m1 and m1 not in MESES):
            continue
        try:
            fin = date(int(a2), MESES[m2], int(d2))
            mes1 = MESES[m1] if m1 else (MESES[m2] if int(d1) <= int(d2) else (MESES[m2] - 2) % 12 + 1)
            anio1 = int(a1) if a1 else (fin.year - 1 if mes1 > fin.month else fin.year)
            inicio = date(anio1, mes1, int(d1))
        except ValueError:
            continue
        if 0 <= (fin - inicio).days <= 13:
            return inicio, fin, None
        normal = fin - timedelta(days=6)
        if normal.day == int(d1):
            return normal, fin, f"fechas corregidas: '{m.group(0)}' → {normal} a {fin}"
    return None

def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).lower()

def descargar(url: str, intentos: int = 3, timeout: int = 60) -> bytes:
    for intento in range(1, intentos + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=CABECERAS), timeout=timeout) as r:
                return r.read()
        except Exception:
            if intento == intentos:
                raise
            time.sleep(PAUSA_SEGUNDOS * intento * 2)

def extraer_anexos(pagina: str, base: str) -> list[dict]:
    """
    Recorre la página en orden: cada vez que aparece un rango de fechas lo recuerda, y el
    siguiente enlace a un Excel (el "Anexo") queda asociado a esas fechas. No depende de
    cómo esté maquetada la tabla.
    """
    anexos, rango = [], None
    for fragmento in re.split(r"(<a\s[^>]*>.*?</a>)", pagina, flags=re.S | re.I):
        if fragmento.lower().startswith("<a"):
            href = re.search(r'href\s*=\s*["\']([^"\']+)["\']', fragmento, re.I)
            if href and rango and re.search(r"\.(xlsx?|zip)(\?|$)", href.group(1), re.I):
                anexos.append({**rango, "url": urljoin(base, html.unescape(href.group(1).strip()))})
                rango = None
            continue
        texto = " ".join(_sin_tildes(html.unescape(re.sub(r"<[^>]+>", " ", fragmento))).split())
        encontrado = interpretar_rango(texto)
        if encontrado:
            inicio, fin, aviso = encontrado
            rango = {"semana_inicio": inicio.isoformat(), "semana_fin": fin.isoformat(), "error": aviso or ""}
    return anexos

def leer_manifiesto(ruta: Path) -> dict:
    if not ruta.exists():
        return {}
    with ruta.open(encoding="utf-8") as f:
        return {fila["url"]: fila for fila in csv.DictReader(f)}

def guardar_manifiesto(ruta: Path, filas: dict) -> None:
    with ruta.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS)
        w.writeheader()
        for fila in sorted(filas.values(), key=lambda x: x["semana_inicio"]):
            w.writerow({k: fila.get(k, "") for k in COLUMNAS})

def ejecutar(desde: int, hasta: int, carpeta: Path, omitir_urls: set | None = None) -> dict:
    """omitir_urls: anexos que ya están cargados en la base (no se vuelven a descargar)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta_manifiesto = carpeta / "manifiesto.csv"
    manifiesto = leer_manifiesto(ruta_manifiesto)
    resumen = {"encontrados": 0, "descargados": 0, "ya_estaban": 0, "ya_cargados": 0, "errores": 0}
    omitir_urls = omitir_urls or set()

    for anio in range(desde, hasta + 1):
        url_pagina = URL_ANIO.format(anio=anio)
        try:
            pagina = descargar(url_pagina).decode("utf-8", errors="replace")
        except Exception as exc:
            print(f"{anio}: no se pudo abrir la página ({exc})")
            continue
        anexos = extraer_anexos(pagina, url_pagina)
        print(f"{anio}: {len(anexos)} anexos en la página")
        resumen["encontrados"] += len(anexos)

        for a in anexos:
            fila = manifiesto.get(a["url"], {**a, "anio_pagina": anio, "estado": "ENCONTRADO", "archivo": ""})
            fila.update(semana_inicio=a["semana_inicio"], semana_fin=a["semana_fin"])
            if a["url"] in omitir_urls:
                resumen["ya_cargados"] += 1
                manifiesto[a["url"]] = {**fila, "estado": "CARGADO"}
                continue
            destino = carpeta / str(anio) / Path(a["url"].split("?")[0]).name
            if fila.get("estado") == "DESCARGADO" and destino.exists():
                resumen["ya_estaban"] += 1
                manifiesto[a["url"]] = fila
                continue
            try:
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(descargar(a["url"]))
                fila.update(estado="DESCARGADO", archivo=str(destino.relative_to(carpeta)), error=a.get("error", ""))
                resumen["descargados"] += 1
            except Exception as exc:
                fila.update(estado="ERROR", error=str(exc)[:300])
                resumen["errores"] += 1
            manifiesto[a["url"]] = fila
            guardar_manifiesto(ruta_manifiesto, manifiesto)
            time.sleep(PAUSA_SEGUNDOS)
        guardar_manifiesto(ruta_manifiesto, manifiesto)
    print(f"Listo: {resumen}. Lista completa en {ruta_manifiesto}")
    return resumen

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--desde", type=int, default=2016)
    p.add_argument("--hasta", type=int, default=date.today().year)
    p.add_argument("--carpeta", type=Path, default=Path("boletines_semanales"))
    a = p.parse_args()
    ejecutar(a.desde, a.hasta, a.carpeta)
