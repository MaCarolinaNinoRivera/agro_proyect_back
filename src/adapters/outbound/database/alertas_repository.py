import json
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.alertas import Alerta

_COLUMNAS = """id, tipo, clave, prioridad, titulo, mensaje, accion, ruta, datos, fecha_dato,
               creada_en, vista_en, atendida_en"""

def _a_dict(f) -> Dict[str, Any]:
    return {
        "id": f[0], "tipo": f[1], "clave": f[2], "prioridad": f[3], "titulo": f[4], "mensaje": f[5],
        "accion": f[6], "ruta": f[7], "datos": f[8] or {}, "fecha_dato": str(f[9]),
        "creada_en": str(f[10]), "vista": f[11] is not None, "atendida": f[12] is not None,
    }

class PostgresAlertasRepository:
    """Tablas inventario.alertas e inventario.precios_objetivo, y las lecturas que alimentan las reglas."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def fiados_por_cobrar(self, usuario_id: str) -> List[dict]:
        """Ventas fiadas con saldo, con la fecha del último abono."""
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT f.id, f.persona_nombre, f.saldo, f.fecha,
                       (SELECT MAX(a.fecha) FROM inventario.abonos a
                        WHERE a.fiado_id = f.id AND a.anulado_en IS NULL) AS ultimo_pago
                FROM inventario.fiados_con_saldo f
                WHERE f.usuario_id = :u AND f.sentido = 'ME_DEBEN' AND f.anulado_en IS NULL AND f.saldo > 0;
            """), {"u": usuario_id}).fetchall()
        return [{"id": f[0], "persona": f[1], "saldo": float(f[2]), "fecha": f[3], "ultimo_pago": f[4]} for f in filas]

    def deudas_con_fecha(self, usuario_id: str) -> List[dict]:
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT id, persona_nombre, saldo, fecha_limite FROM inventario.fiados_con_saldo
                WHERE usuario_id = :u AND sentido = 'DEBO' AND anulado_en IS NULL AND saldo > 0
                  AND fecha_limite IS NOT NULL;
            """), {"u": usuario_id}).fetchall()
        return [{"id": f[0], "persona": f[1], "saldo": float(f[2]), "fecha_limite": f[3]} for f in filas]

    def inventario(self, usuario_id: str) -> List[dict]:
        """
        Cada producto en cada lote, con su mínimo y el último cálculo de días para agotarse.
        Las cantidades que puso la foto no cuentan: no son lo que el campesino tiene.
        """
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT ia.producto_id, ia.lote_id, p.nombre, lf.nombre, ia.cantidad_actual, ia.umbral_minimo,
                       p.unidad_medida, t.dias_estimados_agotamiento, t.calculado_en
                FROM inventario.inventario_actual ia
                JOIN inventario.productos p ON p.id = ia.producto_id
                JOIN inventario.lotes_finca lf ON lf.id = ia.lote_id
                LEFT JOIN LATERAL (
                    SELECT dias_estimados_agotamiento, calculado_en FROM analitica.tendencias_productos t
                    WHERE t.producto_id = ia.producto_id AND t.lote_id = ia.lote_id
                    ORDER BY calculado_en DESC LIMIT 1
                ) t ON TRUE
                WHERE lf.usuario_id = :u AND NOT ia.cantidad_de_foto;
            """), {"u": usuario_id}).fetchall()
        return [
            {"producto_id": f[0], "lote_id": f[1], "producto": f[2], "lote": f[3], "cantidad": float(f[4]),
             "minimo": float(f[5] or 0), "unidad": f[6],
             "dias_agotamiento": float(f[7]) if f[7] is not None else None, "calculado_en": f[8]}
            for f in filas
        ]

    def objetivos_activos(self, usuario_id: str) -> List[dict]:
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT o.id, o.producto_id, p.nombre, o.precio_kg, o.creado_en
                FROM inventario.precios_objetivo o JOIN inventario.productos p ON p.id = o.producto_id
                WHERE o.usuario_id = :u AND o.alcanzado_en IS NULL AND o.cancelado_en IS NULL
                ORDER BY p.nombre;
            """), {"u": usuario_id}).fetchall()
        return [{"id": f[0], "producto_id": f[1], "producto": f[2], "precio_kg": float(f[3]), "creado_en": str(f[4])}
                for f in filas]

    def producto_por_nombre(self, usuario_id: str, nombre: str) -> Optional[int]:
        with self.engine.connect() as c:
            return c.execute(text("""
                SELECT id FROM inventario.productos WHERE usuario_id = :u AND lower(btrim(nombre)) = lower(btrim(:n));
            """), {"u": usuario_id, "n": nombre}).scalar()

    def guardar_objetivo(self, usuario_id: str, producto_id: int, precio_kg: float) -> dict:
        """Un objetivo activo por producto: el nuevo reemplaza al anterior."""
        params = {"u": usuario_id, "p": producto_id, "precio": precio_kg}
        with self.engine.begin() as c:
            c.execute(text("""
                UPDATE inventario.precios_objetivo SET cancelado_en = CURRENT_TIMESTAMP
                WHERE usuario_id = :u AND producto_id = :p AND alcanzado_en IS NULL AND cancelado_en IS NULL;
            """), params)
            fila = c.execute(text("""
                INSERT INTO inventario.precios_objetivo (usuario_id, producto_id, precio_kg)
                VALUES (:u, :p, :precio) RETURNING id;
            """), params).fetchone()
        return {"id": fila[0], "producto_id": producto_id, "precio_kg": precio_kg}

    def cancelar_objetivo(self, usuario_id: str, objetivo_id: int) -> bool:
        with self.engine.begin() as c:
            return c.execute(text("""
                UPDATE inventario.precios_objetivo SET cancelado_en = CURRENT_TIMESTAMP
                WHERE id = :id AND usuario_id = :u AND alcanzado_en IS NULL AND cancelado_en IS NULL;
            """), {"id": objetivo_id, "u": usuario_id}).rowcount > 0

    def claves(self, usuario_id: str) -> Set[str]:
        with self.engine.connect() as c:
            return {f[0] for f in c.execute(text(
                "SELECT clave FROM inventario.alertas WHERE usuario_id = :u;"), {"u": usuario_id})}

    def guardar(self, usuario_id: str, alertas: List[Alerta]) -> List[dict]:
        """
        Guarda las nuevas. Si dos revisiones corren a la vez, la clave única evita duplicados.
        Un objetivo de precio alcanzado queda marcado para no volver a sonar.
        """
        creadas = []
        with self.engine.begin() as c:
            for a in alertas:
                fila = c.execute(text(f"""
                    INSERT INTO inventario.alertas
                        (usuario_id, tipo, clave, prioridad, titulo, mensaje, accion, ruta, datos, fecha_dato)
                    VALUES (:u, :tipo, :clave, :prioridad, :titulo, :mensaje, :accion, :ruta, CAST(:datos AS jsonb), :fecha)
                    ON CONFLICT (usuario_id, clave) DO NOTHING
                    RETURNING {_COLUMNAS};
                """), {"u": usuario_id, "tipo": a.tipo, "clave": a.clave[:120], "prioridad": a.prioridad,
                       "titulo": a.titulo[:160], "mensaje": a.mensaje, "accion": a.accion, "ruta": a.ruta,
                       "datos": json.dumps(a.datos, default=str), "fecha": a.fecha_dato}).fetchone()
                if not fila:
                    continue
                creadas.append(_a_dict(fila))
                if a.tipo == "PRECIO_OBJETIVO" and a.datos.get("objetivo_id"):
                    c.execute(text("""
                        UPDATE inventario.precios_objetivo SET alcanzado_en = CURRENT_TIMESTAMP
                        WHERE id = :id AND usuario_id = :u;
                    """), {"id": a.datos["objetivo_id"], "u": usuario_id})
        return creadas

    def listar(self, usuario_id: str, solo_nuevas: bool = False, limite: int = 50) -> List[dict]:
        filtro = "AND vista_en IS NULL" if solo_nuevas else ""
        with self.engine.connect() as c:
            filas = c.execute(text(f"""
                SELECT {_COLUMNAS} FROM inventario.alertas
                WHERE usuario_id = :u {filtro}
                ORDER BY (vista_en IS NULL) DESC, prioridad, creada_en DESC
                LIMIT :limite;
            """), {"u": usuario_id, "limite": limite}).fetchall()
        return [_a_dict(f) for f in filas]

    def creadas_hoy(self, usuario_id: str) -> int:
        """Cuántas alertas se le crearon hoy (día de Colombia): el tope de "pocas" es por día."""
        with self.engine.connect() as c:
            return int(c.execute(text("""
                SELECT COUNT(*) FROM inventario.alertas
                WHERE usuario_id = :u
                  AND (creada_en AT TIME ZONE 'America/Bogota')::date = (now() AT TIME ZONE 'America/Bogota')::date;
            """), {"u": usuario_id}).scalar())

    def contar_nuevas(self, usuario_id: str) -> int:
        with self.engine.connect() as c:
            return int(c.execute(text(
                "SELECT COUNT(*) FROM inventario.alertas WHERE usuario_id = :u AND vista_en IS NULL;"
            ), {"u": usuario_id}).scalar())

    def marcar_vistas(self, usuario_id: str, ids: List[int]) -> int:
        if not ids:
            return 0
        with self.engine.begin() as c:
            return c.execute(text("""
                UPDATE inventario.alertas SET vista_en = CURRENT_TIMESTAMP
                WHERE usuario_id = :u AND id = ANY(:ids) AND vista_en IS NULL;
            """), {"u": usuario_id, "ids": list(ids)}).rowcount

    def marcar_atendida(self, usuario_id: str, alerta_id: int) -> bool:
        with self.engine.begin() as c:
            return c.execute(text("""
                UPDATE inventario.alertas
                SET atendida_en = COALESCE(atendida_en, CURRENT_TIMESTAMP),
                    vista_en = COALESCE(vista_en, CURRENT_TIMESTAMP)
                WHERE usuario_id = :u AND id = :id;
            """), {"u": usuario_id, "id": alerta_id}).rowcount > 0

    def usuarios_activos(self, dias: int = 30) -> List[str]:
        """Para la revisión diaria del programador: quienes registraron algo en el último mes."""
        with self.engine.connect() as c:
            return [str(f[0]) for f in c.execute(text("""
                SELECT DISTINCT usuario_id FROM (
                    SELECT usuario_id FROM inventario.gastos WHERE creado_en >= now() - make_interval(days => :d)
                    UNION SELECT usuario_id FROM inventario.movimientos_inventario WHERE creado_en >= now() - make_interval(days => :d)
                    UNION SELECT usuario_id FROM inventario.fiados WHERE anulado_en IS NULL
                ) x;
            """), {"d": dias})]
