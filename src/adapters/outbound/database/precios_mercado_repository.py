import json
from datetime import date, datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

FUENTE_SIPSA = "SIPSA-DANE SOAP"
TAMANO_LOTE = 5000

def _a_iso(valor) -> Optional[str]:
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    return valor

class PreciosMercadoRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def guardar_precios(self, filas: list[dict], operacion: str) -> dict:
        """
        Inserta o actualiza precios ya agrupados por (fecha, producto_norm, ciudad).
        Si el precio no cambió, no toca la fila. Devuelve cuántas se insertaron y actualizaron.
        """
        insertados = actualizados = 0
        consulta = text("""
            INSERT INTO mercado.precios_diarios
                (fecha, cod_producto, producto, producto_norm, ciudad, precio,
                 n_registros, reg_id, fecha_publicacion, operacion)
            SELECT x.fecha, x.cod_producto, x.producto, x.producto_norm, x.ciudad, x.precio,
                   x.n_registros, x.reg_id, x.fecha_publicacion, :operacion
            FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(
                fecha DATE, cod_producto INT, producto TEXT, producto_norm TEXT, ciudad TEXT,
                precio NUMERIC, n_registros INT, reg_id BIGINT, fecha_publicacion TIMESTAMPTZ)
            ON CONFLICT ON CONSTRAINT precios_diarios_unico DO UPDATE SET
                precio = EXCLUDED.precio,
                cod_producto = COALESCE(EXCLUDED.cod_producto, mercado.precios_diarios.cod_producto),
                n_registros = EXCLUDED.n_registros,
                reg_id = EXCLUDED.reg_id,
                fecha_publicacion = EXCLUDED.fecha_publicacion,
                operacion = EXCLUDED.operacion,
                actualizado_en = now()
            WHERE mercado.precios_diarios.precio IS DISTINCT FROM EXCLUDED.precio
            RETURNING (xmax = 0) AS insertado;
        """)
        with self.engine.begin() as conexion:
            for i in range(0, len(filas), TAMANO_LOTE):
                lote = [{k: _a_iso(v) for k, v in f.items()} for f in filas[i:i + TAMANO_LOTE]]
                for (insertado,) in conexion.execute(consulta, {"filas": json.dumps(lote), "operacion": operacion}):
                    if insertado:
                        insertados += 1
                    else:
                        actualizados += 1
        return {"insertados": insertados, "actualizados": actualizados}

    def iniciar_ingesta(self, fuente: str = FUENTE_SIPSA) -> int:
        with self.engine.begin() as conexion:
            return conexion.execute(
                text("INSERT INTO mercado.ingestas (fuente) VALUES (:fuente) RETURNING id;"), {"fuente": fuente}
            ).scalar_one()

    def terminar_ingesta(self, ingesta_id: int, estado: str, **datos) -> None:
        campos = ["estado = :estado", "terminada_en = now()",
                  "duracion_segundos = EXTRACT(EPOCH FROM now() - iniciada_en)"]
        for nombre in ("registros_recibidos", "registros_validos", "insertados", "actualizados",
                       "fecha_dato_min", "fecha_dato_max", "error"):
            if nombre in datos:
                campos.append(f"{nombre} = :{nombre}")
        with self.engine.begin() as conexion:
            conexion.execute(
                text(f"UPDATE mercado.ingestas SET {', '.join(campos)} WHERE id = :id;"),
                {"id": ingesta_id, "estado": estado, **datos},
            )

    def ingesta_en_curso(self, fuente: str = FUENTE_SIPSA, minutos_maximos: int = 30) -> Optional[dict]:
        """
        La ingesta que está corriendo, si hay una. Una que lleva más de "minutos_maximos"
        en curso se considera abandonada (por ejemplo, si el servidor se reinició).
        """
        with self.engine.connect() as conexion:
            fila = conexion.execute(text("""
                SELECT id, iniciada_en FROM mercado.ingestas
                WHERE fuente = :fuente AND estado = 'EN_CURSO'
                  AND iniciada_en > now() - make_interval(mins => :minutos)
                ORDER BY id DESC LIMIT 1;
            """), {"fuente": fuente, "minutos": minutos_maximos}).fetchone()
        return {"id": fila[0], "iniciada_en": fila[1]} if fila else None

    def listar_ingestas(self, limite: int = 20) -> list[dict]:
        with self.engine.connect() as conexion:
            filas = conexion.execute(text("""
                SELECT id, fuente, estado, iniciada_en, terminada_en, duracion_segundos,
                       registros_recibidos, registros_validos, insertados, actualizados,
                       fecha_dato_min, fecha_dato_max, error
                FROM mercado.ingestas ORDER BY id DESC LIMIT :limite;
            """), {"limite": limite}).fetchall()
        return [dict(f._mapping) for f in filas]

    def resumen_precios(self) -> dict:
        """Cuánta historia de precios hay guardada."""
        with self.engine.connect() as conexion:
            f = conexion.execute(text("""
                SELECT MIN(fecha), MAX(fecha), COUNT(*), COUNT(DISTINCT producto_norm), COUNT(DISTINCT ciudad)
                FROM mercado.precios_diarios;
            """)).one()
        return {"fecha_min": f[0], "fecha_max": f[1], "registros": f[2], "productos": f[3], "ciudades": f[4]}

    def fecha_mas_reciente(self) -> Optional[date]:
        with self.engine.connect() as conexion:
            return conexion.execute(text("SELECT MAX(fecha) FROM mercado.precios_diarios;")).scalar()

    def ultima_ingesta_exitosa(self, fuente: str = FUENTE_SIPSA) -> Optional[datetime]:
        with self.engine.connect() as conexion:
            return conexion.execute(text("""
                SELECT MAX(terminada_en) FROM mercado.ingestas WHERE fuente = :fuente AND estado = 'OK';
            """), {"fuente": fuente}).scalar()

    def leer_precios_desde(self, desde: date) -> list[dict]:
        """Precios desde una fecha, con la misma forma que usa el índice del adaptador SIPSA."""
        with self.engine.connect() as conexion:
            filas = conexion.execute(text("""
                SELECT fecha, producto, producto_norm, ciudad, precio
                FROM mercado.precios_diarios
                WHERE fecha >= :desde;
            """), {"desde": desde}).fetchall()
        return [
            {"fecha": f[0], "producto": f[1], "producto_norm": f[2], "mercado": f[3] or None, "precio": float(f[4])}
            for f in filas
        ]
