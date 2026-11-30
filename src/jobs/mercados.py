import re
import unicodedata

from sqlalchemy import text

def normalizar_mercado(texto) -> str:
    t = unicodedata.normalize("NFKD", " ".join(str(texto or "").replace("*", " ").split()))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower().replace("d,c,", "d.c.")
    return re.sub(r"[\s.,;]+$", "", " ".join(t.split()))

class Canonizador:
    """Se crea una vez por carga: lee las equivalencias y cómo se muestra cada mercado."""

    def __init__(self, engine):
        with engine.connect() as c:
            self.equivalencias = dict(c.execute(text(
                "SELECT variante_norm, canonico_norm FROM mercado.equivalencias_mercado")).fetchall())
            self.mostrar = {f[0]: (f[1], f[2], f[3]) for f in c.execute(text("""
                SELECT DISTINCT ON (mercado_norm) mercado_norm, mercado, ciudad, central
                FROM mercado.precios_semanales_central ORDER BY mercado_norm, id DESC""")).fetchall()}

    def aplicar(self, fila: dict) -> dict:
        """Ajusta mercado_norm (y, si el mercado ya existe, cómo se muestra) a su nombre canónico."""
        norm = normalizar_mercado(fila["mercado"])
        norm = self.equivalencias.get(norm, norm)
        fila["mercado_norm"] = norm
        if norm in self.mostrar:
            fila["mercado"], fila["ciudad"], fila["central"] = self.mostrar[norm]
        return fila
