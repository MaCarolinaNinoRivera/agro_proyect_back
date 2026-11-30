from __future__ import annotations

import difflib
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

ParecidoMinimo = 0.72
MaxSugerencias = 3

Buscar = Callable[[List[str], str], Tuple[Optional[str], Any, Any]]


def normalizar(texto: Any) -> str:
    """Minúsculas, sin tildes, sin asteriscos ni espacios repetidos (igual que el buscador de SIPSA)."""
    texto = " ".join(str(texto or "").replace("*", " ").split())
    texto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in texto if not unicodedata.combining(c)).lower()


class ReconocedorProductos:
    def __init__(self, buscar: Buscar, catalogo: Callable[[], List[str]], sinonimos: Dict[str, str],
                 conocidos: Iterable[str] = ()):
        """
        buscar: el buscador de SIPSA (el mismo de Tendencias y del Panorama).
        catalogo: función que devuelve los nombres del DANE (normalizados) con precios recientes.
        sinonimos: nombre común → nombre del DANE ("cebolla larga" → "cebolla junca").
        conocidos: otros productos reales aunque el DANE no los reporte (las fichas de la IA de
                   fotos: "granada", "níspero"…). Se reconocen, pero sin precio.
        """
        self.buscar = buscar
        self.catalogo = catalogo
        self.comunes = {normalizar(k) for k in sinonimos}
        self.conocidos = {normalizar(k) for k in conocidos}

    def _sipsa_de(self, nombres: List[str], nombre: str) -> Optional[str]:
        try:
            return self.buscar(nombres, nombre)[0] or None
        except Exception:
            return None

    def reconocer(self, nombre: str, existentes: Iterable[str] = (), ciudad: Optional[str] = None,
                  locales: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """
        Lo de siempre (reconocido, parecido, no reconocido…) y, si se conocen la ciudad del usuario
        y los productos que el DANE reporta allí (`locales`), el campo `en_tu_ciudad`:
          - si la ciudad no reporta el producto, las variedades del mismo producto que sí reporta
            ("En Tunja no se reporta papa parda pastusa, pero sí papa superior, papa única…").
        """
        resultado = self._reconocer(nombre, existentes)
        p = resultado.get("producto_sipsa")
        if resultado["estado"] != "reconocido" or not p or not ciudad or locales is None:
            return resultado
        locales = sorted({normalizar(x) for x in locales})
        bonita = ciudad.title() if ciudad.isupper() else ciudad
        if p in locales:
            return {**resultado, "en_tu_ciudad": {"ciudad": bonita, "reporta": True, "variedades": [], "mensaje": None}}
        primera = p.split()[0]
        variedades = [x for x in locales if x.split()[0] == primera and x != p][:6]
        mensaje = (f"En {bonita} el DANE no reporta «{p}», pero sí estas variedades. Si siembras una de ellas, "
                   "elígela para ver los precios de tu ciudad." if variedades else
                   f"En {bonita} el DANE no reporta «{p}». Verás el precio de la central más cercana que sí lo reporte.")
        return {**resultado, "en_tu_ciudad": {"ciudad": bonita, "reporta": False, "variedades": variedades, "mensaje": mensaje}}

    def _reconocer(self, nombre: str, existentes: Iterable[str] = ()) -> Dict[str, Any]:
        n = normalizar(nombre)
        ya_existe = any(normalizar(e) == n for e in existentes)
        base = {"nombre": nombre, "normalizado": n, "ya_existe": ya_existe, "producto_sipsa": None, "sugerencias": []}

        if len(n.replace(" ", "")) < 3:
            return {**base, "estado": "incompleto", "mensaje": "Escribe el nombre completo del producto."}

        sipsa = self.catalogo()
        conjunto_sipsa = set(sipsa)

        if n in conjunto_sipsa or n in self.comunes or n in self.conocidos:
            p = self._sipsa_de(sipsa, n)
            if p and n not in self.comunes and n not in conjunto_sipsa and not set(n.split()) <= set(p.split()):
                p = None
            return {**base, "estado": "reconocido", "producto_sipsa": p,
                    "mensaje": "Nombre reconocido." if p else "Es un nombre conocido, pero el DANE no reporta su precio."}

        encontrado = self._sipsa_de(sipsa, n)
        if encontrado and set(n.split()) <= set(encontrado.split()):
            return {**base, "estado": "reconocido", "producto_sipsa": encontrado, "mensaje": "Nombre reconocido."}

        validos = conjunto_sipsa | self.comunes | self.conocidos | {x.split()[0] for x in sipsa if len(x.split()[0]) >= 4}
        parecidos = difflib.get_close_matches(n, list(validos), n=8, cutoff=ParecidoMinimo)
        if encontrado and encontrado not in parecidos:
            parecidos.append(encontrado)
        sugerencias: List[Dict[str, Optional[str]]] = []
        vistos = set()
        for s in parecidos:
            if s in vistos:
                continue
            vistos.add(s)
            sugerencias.append({"nombre": s, "producto_sipsa": self._sipsa_de(sipsa, s)})
            if len(sugerencias) == MaxSugerencias:
                break
        if sugerencias:
            return {**base, "estado": "parecido", "sugerencias": sugerencias,
                    "mensaje": "No lo reconocemos así. ¿Quisiste decir alguno de estos?"}

        return {**base, "estado": "no_reconocido",
                "mensaje": "No lo encontramos en los precios del DANE. Revisa cómo está escrito."}
