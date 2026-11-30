import json
from datetime import date

import pandas as pd
from sqlalchemy import text

from src.adapters.outbound.database.connection import get_engine


class RepositorioML:
    def __init__(self, engine=None):
        self.engine = engine or get_engine()

    def precios_semanales(self, desde: date) -> pd.DataFrame:
        """Servicio diario por ciudad → mediana de cada semana (jueves a miércoles)."""
        return pd.read_sql(text("""
            SELECT (fecha - ((EXTRACT(ISODOW FROM fecha)::int + 3) % 7))::date AS semana,
                   ciudad, producto_norm AS producto,
                   PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY precio)::float AS precio, COUNT(*) AS dias
            FROM mercado.precios_diarios WHERE fecha >= :desde GROUP BY 1, 2, 3
        """), self.engine, params={"desde": desde})

    def precios_semanales_central(self, desde: date, grupos_excluidos: tuple) -> pd.DataFrame:
        """Boletines + servicio semanal, por central. El grupo vacío (filas del servicio) se completa
        con el grupo más frecuente del producto."""
        return pd.read_sql(text("""
            WITH grupo_producto AS (
                SELECT DISTINCT ON (producto_norm) producto_norm, grupo
                FROM mercado.precios_semanales_central WHERE grupo IS NOT NULL
                GROUP BY producto_norm, grupo ORDER BY producto_norm, COUNT(*) DESC
            )
            SELECT p.semana_inicio, p.mercado_norm, p.mercado, p.ciudad, p.producto_norm,
                   COALESCE(p.grupo, g.grupo) AS grupo, p.precio_medio::float AS precio_medio,
                   p.precio_minimo::float AS precio_minimo, p.precio_maximo::float AS precio_maximo
            FROM mercado.precios_semanales_central p
            LEFT JOIN grupo_producto g ON g.producto_norm = p.producto_norm
            WHERE p.semana_inicio >= :desde AND COALESCE(p.grupo, g.grupo, '') <> ALL(:excluidos)
        """), self.engine, params={"desde": desde, "excluidos": list(grupos_excluidos)})

    def ultima_semana_central(self) -> date | None:
        """Última semana publicada de verdad: con al menos la mitad de los precios de una semana típica
        (una semana con pocos precios está a medias)."""
        with self.engine.connect() as c:
            return c.execute(text("""
                WITH s AS (
                    SELECT semana_inicio, COUNT(*) AS n FROM mercado.precios_semanales_central
                    WHERE semana_inicio >= (SELECT MAX(semana_inicio) FROM mercado.precios_semanales_central) - 120
                    GROUP BY 1)
                SELECT MAX(semana_inicio) FROM s
                WHERE n >= 0.5 * (SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY n) FROM s)
            """)).scalar()

    def abastecimiento_semanal(self) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT semana_inicio AS semana, ciudad, grupo, toneladas::float AS toneladas
            FROM mercado.abastecimiento_semanal
        """), self.engine)

    def oni(self) -> pd.Series:
        d = pd.read_sql(text("SELECT mes, valor::float AS oni FROM mercado.oni"), self.engine)
        return d.set_index(pd.to_datetime(d.mes)).oni

    def grupos_de_productos(self) -> dict:
        d = pd.read_sql(text("""
            SELECT COALESCE(e.producto_referencia, m.producto_norm) AS producto, m.grupo, COUNT(*) AS n
            FROM mercado.precios_mensuales m
            LEFT JOIN mercado.equivalencias_producto e ON e.producto_norm = m.producto_norm
            WHERE m.grupo IN ('FRUTAS', 'VERDURAS Y HORTALIZAS', 'TUBERCULOS, RAICES Y PLATANOS')
            GROUP BY 1, 2
        """), self.engine)
        d = d.sort_values("n", ascending=False).drop_duplicates("producto")
        return dict(zip(d.producto, d.grupo))

    def ultima_fecha_precios(self) -> date | None:
        with self.engine.connect() as c:
            return c.execute(text("SELECT MAX(fecha) FROM mercado.precios_diarios")).scalar()

    def iniciar_ejecucion(self, tarea: str, origen: str, tipo_modelo: str, modelo_id: int | None = None) -> int:
        with self.engine.begin() as c:
            return c.execute(text("""
                INSERT INTO ml.ejecuciones (tipo, origen, modelo_id, tipo_modelo) VALUES (:t, :o, :m, :tm) RETURNING id
            """), {"t": tarea, "o": origen, "m": modelo_id, "tm": tipo_modelo}).scalar_one()

    def terminar_ejecucion(self, ejecucion_id: int, estado: str, **datos) -> None:
        with self.engine.begin() as c:
            c.execute(text("""
                UPDATE ml.ejecuciones SET estado = :estado, terminada_en = now(),
                       duracion_segundos = EXTRACT(EPOCH FROM now() - iniciada_en),
                       modelo_id = COALESCE(:modelo_id, modelo_id), datos_hasta = :datos_hasta,
                       filas = :filas, detalle = CAST(:detalle AS jsonb), error = :error
                WHERE id = :id
            """), {"id": ejecucion_id, "estado": estado, "modelo_id": datos.get("modelo_id"),
                   "datos_hasta": datos.get("datos_hasta"), "filas": datos.get("filas"),
                   "detalle": json.dumps(datos.get("detalle", {}), default=str), "error": datos.get("error")})

    def ultima_ejecucion_ok(self, tarea: str, tipo_modelo: str):
        with self.engine.connect() as c:
            return c.execute(text("""
                SELECT MAX(terminada_en) FROM ml.ejecuciones WHERE tipo = :t AND tipo_modelo = :tm AND estado = 'OK'
            """), {"t": tarea, "tm": tipo_modelo}).scalar()

    def guardar_modelo(self, **m) -> int:
        with self.engine.begin() as c:
            return c.execute(text("""
                INSERT INTO ml.modelos (version, tipo, estado, horizontes, entrenamiento_desde, entrenamiento_hasta,
                    evaluacion_desde, evaluacion_hasta, n_series, n_filas, variables, hiperparametros,
                    umbrales_alerta, version_codigo, metricas, artefacto, artefacto_sha256, artefacto_bytes, notas)
                VALUES (:version, :tipo, 'CANDIDATO', :horizontes, :entrenamiento_desde, :entrenamiento_hasta,
                    :evaluacion_desde, :evaluacion_hasta, :n_series, :n_filas, CAST(:variables AS jsonb),
                    CAST(:hiperparametros AS jsonb), CAST(:umbrales AS jsonb), :version_codigo,
                    CAST(:metricas AS jsonb), :artefacto, :sha256, :bytes, :notas)
                RETURNING id
            """), {**m, "variables": json.dumps(m["variables"]), "hiperparametros": json.dumps(m["hiperparametros"]),
                   "umbrales": json.dumps(m["umbrales"]), "metricas": json.dumps(m["metricas"]),
                   "bytes": len(m["artefacto"])}).scalar_one()

    def guardar_metricas(self, modelo_id: int, filas: list[dict]) -> None:
        if not filas:
            return
        with self.engine.begin() as c:
            for i in range(0, len(filas), 5000):
                c.execute(text("""
                    INSERT INTO ml.metricas_modelo (modelo_id, horizonte, periodo, ciudad, mercado, producto, n, mae_pct,
                        mae_regla_pct, mejora_pct, acierto_direccion, n_alertas, acierto_alertas, cobertura_rango)
                    SELECT :modelo_id, x.horizonte, x.periodo, x.ciudad, x.mercado, x.producto, x.n, x.mae_pct, x.mae_regla_pct,
                           x.mejora_pct, x.acierto_direccion, x.n_alertas, x.acierto_alertas, x.cobertura_rango
                    FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(horizonte INT, periodo TEXT, ciudad TEXT, mercado TEXT,
                        producto TEXT, n INT, mae_pct NUMERIC, mae_regla_pct NUMERIC, mejora_pct NUMERIC,
                        acierto_direccion NUMERIC, n_alertas INT, acierto_alertas NUMERIC, cobertura_rango NUMERIC)
                    ON CONFLICT ON CONSTRAINT metricas_modelo_unico DO NOTHING
                """), {"modelo_id": modelo_id, "filas": json.dumps(filas[i:i + 5000], default=float)})

    def campeon(self, tipo_modelo: str, con_artefacto: bool = True) -> dict | None:
        columnas = "id, version, tipo, metricas, umbrales_alerta" + (", artefacto, artefacto_sha256" if con_artefacto else "")
        with self.engine.connect() as c:
            f = c.execute(text(f"SELECT {columnas} FROM ml.modelos WHERE estado = 'CAMPEON' AND tipo = :t LIMIT 1"),
                          {"t": tipo_modelo}).mappings().first()
        return dict(f) if f else None

    def cambiar_estado(self, modelo_id: int, estado: str, notas: str | None = None) -> None:
        with self.engine.begin() as c:
            if estado == "CAMPEON":
                c.execute(text("""
                    UPDATE ml.modelos SET estado = 'RETIRADO', retirado_en = now()
                    WHERE estado = 'CAMPEON' AND tipo = (SELECT tipo FROM ml.modelos WHERE id = :id)
                """), {"id": modelo_id})
                c.execute(text("UPDATE ml.modelos SET estado = 'CAMPEON', promovido_en = now(), "
                               "notas = COALESCE(:n, notas) WHERE id = :id"), {"id": modelo_id, "n": notas})
            else:
                c.execute(text("UPDATE ml.modelos SET estado = :e, notas = COALESCE(:n, notas) WHERE id = :id"),
                          {"id": modelo_id, "e": estado, "n": notas})

    def confiabilidad(self, tipo_modelo: str) -> pd.DataFrame:
        return pd.read_sql(text("SELECT * FROM ml.confiabilidad WHERE tipo = :t"), self.engine, params={"t": tipo_modelo})

    def guardar_confiabilidad(self, tipo_modelo: str, filas: list[dict], sobrescribir: bool) -> list[dict]:
        """
        sobrescribir=False: solo inserta las que no existen (al promover un modelo no se pisa la
        historia medida en producción). Devuelve las que pasaron de activas a apagadas.
        """
        if not filas:
            return []
        actual = self.confiabilidad(tipo_modelo)
        previas = {(r.ciudad, r.mercado, r.producto, r.horizonte): r.alertas_activas for r in actual.itertuples()}
        nuevas = [f for f in filas if sobrescribir or (f["ciudad"], f.get("mercado", ""), f["producto"], f["horizonte"]) not in previas]
        apagadas = [f for f in nuevas if previas.get((f["ciudad"], f.get("mercado", ""), f["producto"], f["horizonte"])) and not f["alertas_activas"]]
        with self.engine.begin() as c:
            for i in range(0, len(nuevas), 5000):
                c.execute(text("""
                    INSERT INTO ml.confiabilidad (tipo, ciudad, mercado, producto, horizonte, alertas_activas, familia,
                        semanas_evaluadas, n_alertas, acierto_alertas, mejora_pct, motivo, actualizado_en)
                    SELECT :tipo, x.ciudad, COALESCE(x.mercado, ''), x.producto, x.horizonte, x.alertas_activas, NULL,
                           x.semanas_evaluadas, x.n_alertas, x.acierto_alertas, x.mejora_pct, x.motivo, now()
                    FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(ciudad TEXT, mercado TEXT, producto TEXT, horizonte INT,
                        alertas_activas BOOLEAN, semanas_evaluadas INT, n_alertas INT, acierto_alertas NUMERIC,
                        mejora_pct NUMERIC, motivo TEXT)
                    ON CONFLICT ON CONSTRAINT confiabilidad_pkey DO UPDATE SET
                        alertas_activas = EXCLUDED.alertas_activas, semanas_evaluadas = EXCLUDED.semanas_evaluadas,
                        n_alertas = EXCLUDED.n_alertas, acierto_alertas = EXCLUDED.acierto_alertas,
                        mejora_pct = COALESCE(EXCLUDED.mejora_pct, ml.confiabilidad.mejora_pct),
                        motivo = EXCLUDED.motivo, actualizado_en = now()
                """), {"tipo": tipo_modelo, "filas": json.dumps(nuevas[i:i + 5000], default=float)})
        return apagadas

    def guardar_pronosticos(self, filas: list[dict]) -> int:
        n = 0
        with self.engine.begin() as c:
            for i in range(0, len(filas), 5000):
                n += c.execute(text("""
                    INSERT INTO ml.pronosticos (modelo_id, ejecucion_id, ciudad, mercado, producto, semana_base, horizonte,
                        semana_objetivo, precio_base, cambio_esperado_pct, cambio_crudo_pct, rango_inferior_pct,
                        rango_superior_pct, direccion, alerta, confiable, razones)
                    SELECT x.modelo_id, x.ejecucion_id, x.ciudad, x.mercado, x.producto, x.semana_base, x.horizonte,
                           x.semana_objetivo, x.precio_base, x.cambio_esperado_pct, x.cambio_crudo_pct, x.rango_inferior_pct,
                           x.rango_superior_pct, x.direccion, x.alerta, x.confiable, x.razones
                    FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(modelo_id BIGINT, ejecucion_id BIGINT, ciudad TEXT,
                        mercado TEXT, producto TEXT, semana_base DATE, horizonte INT, semana_objetivo DATE, precio_base NUMERIC,
                        cambio_esperado_pct NUMERIC, cambio_crudo_pct NUMERIC, rango_inferior_pct NUMERIC, rango_superior_pct NUMERIC,
                        direccion TEXT, alerta BOOLEAN, confiable BOOLEAN, razones JSONB)
                    ON CONFLICT ON CONSTRAINT pronosticos_unico DO UPDATE SET
                        ejecucion_id = EXCLUDED.ejecucion_id, precio_base = EXCLUDED.precio_base,
                        cambio_esperado_pct = EXCLUDED.cambio_esperado_pct, cambio_crudo_pct = EXCLUDED.cambio_crudo_pct,
                        rango_inferior_pct = EXCLUDED.rango_inferior_pct,
                        rango_superior_pct = EXCLUDED.rango_superior_pct, direccion = EXCLUDED.direccion,
                        alerta = EXCLUDED.alerta, confiable = EXCLUDED.confiable, razones = EXCLUDED.razones,
                        actualizado_en = now()
                """), {"filas": json.dumps(filas[i:i + 5000], default=str)}).rowcount
        return n

    def pronosticos_por_evaluar(self, hasta_semana: date, tipo_modelo: str) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT p.id, p.modelo_id, p.ciudad, p.mercado, p.producto, p.semana_base, p.horizonte, p.semana_objetivo,
                   p.precio_base, p.cambio_esperado_pct::float AS cambio_esperado_pct, p.direccion, p.alerta
            FROM ml.pronosticos p JOIN ml.modelos m ON m.id = p.modelo_id AND m.tipo = :tipo
            WHERE p.evaluado_en IS NULL AND p.semana_objetivo <= :hasta
        """), self.engine, params={"hasta": hasta_semana, "tipo": tipo_modelo})

    def guardar_evaluaciones(self, filas: list[dict]) -> None:
        with self.engine.begin() as c:
            for i in range(0, len(filas), 5000):
                c.execute(text("""
                    UPDATE ml.pronosticos p SET precio_real = x.precio_real, cambio_real_pct = x.cambio_real_pct,
                           error_abs_pct = x.error_abs_pct, acerto_direccion = x.acerto_direccion, evaluado_en = now()
                    FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(id BIGINT, precio_real NUMERIC,
                         cambio_real_pct NUMERIC, error_abs_pct NUMERIC, acerto_direccion BOOLEAN)
                    WHERE p.id = x.id
                """), {"filas": json.dumps(filas[i:i + 5000], default=float)})

    def pronosticos_evaluados(self, desde_semana: date, tipo_modelo: str) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT p.modelo_id, p.ciudad, p.mercado, p.producto, p.horizonte, p.semana_objetivo, p.alerta, p.acerto_direccion,
                   p.direccion, p.cambio_real_pct::float AS cambio_real_pct, p.rango_inferior_pct::float AS rango_inferior_pct,
                   p.rango_superior_pct::float AS rango_superior_pct,
                   p.error_abs_pct::float AS error_abs_pct, ABS(p.cambio_real_pct)::float AS error_regla_pct
            FROM ml.pronosticos p JOIN ml.modelos m ON m.id = p.modelo_id AND m.tipo = :tipo
            WHERE p.evaluado_en IS NOT NULL AND p.semana_objetivo >= :desde
        """), self.engine, params={"desde": desde_semana, "tipo": tipo_modelo})

    def guardar_monitoreo(self, filas: list[dict]) -> None:
        with self.engine.begin() as c:
            for i in range(0, len(filas), 5000):
                c.execute(text("""
                    INSERT INTO ml.monitoreo_semanal (semana, modelo_id, horizonte, ciudad, mercado, producto, n, mae_pct,
                        mae_regla_pct, n_alertas, aciertos_alertas, n_mov_grandes, mov_anunciados, n_rango, en_rango, pinball_pct)
                    SELECT x.semana, x.modelo_id, x.horizonte, x.ciudad, x.mercado, x.producto, x.n, x.mae_pct,
                           x.mae_regla_pct, x.n_alertas, x.aciertos_alertas, x.n_mov_grandes, x.mov_anunciados,
                           x.n_rango, x.en_rango, x.pinball_pct
                    FROM jsonb_to_recordset(CAST(:filas AS jsonb)) AS x(semana DATE, modelo_id BIGINT, horizonte INT,
                        ciudad TEXT, mercado TEXT, producto TEXT, n INT, mae_pct NUMERIC, mae_regla_pct NUMERIC,
                        n_alertas INT, aciertos_alertas INT, n_mov_grandes INT, mov_anunciados INT, n_rango INT,
                        en_rango INT, pinball_pct NUMERIC)
                    ON CONFLICT ON CONSTRAINT monitoreo_semanal_unico DO UPDATE SET
                        n = EXCLUDED.n, mae_pct = EXCLUDED.mae_pct, mae_regla_pct = EXCLUDED.mae_regla_pct,
                        n_alertas = EXCLUDED.n_alertas, aciertos_alertas = EXCLUDED.aciertos_alertas,
                        n_mov_grandes = EXCLUDED.n_mov_grandes, mov_anunciados = EXCLUDED.mov_anunciados,
                        n_rango = EXCLUDED.n_rango, en_rango = EXCLUDED.en_rango, pinball_pct = EXCLUDED.pinball_pct
                """), {"filas": json.dumps(filas[i:i + 5000], default=str)})

    def monitoreo_global(self, horizonte: int, semanas: int, tipo_modelo: str) -> pd.DataFrame:
        return pd.read_sql(text("""
            SELECT semana, mae_pct::float AS mae, mae_regla_pct::float AS regla FROM ml.monitoreo_semanal
            WHERE ciudad = '' AND mercado = '' AND producto = '' AND horizonte = :h
              AND modelo_id = (SELECT id FROM ml.modelos WHERE estado = 'CAMPEON' AND tipo = :tipo)
            ORDER BY semana DESC LIMIT :n
        """), self.engine, params={"h": horizonte, "n": semanas, "tipo": tipo_modelo})

    def crear_alarma(self, tipo: str, mensaje: str, severidad: str = "MEDIA", **datos) -> bool:
        """No repite una alarma igual que siga pendiente de la última semana."""
        with self.engine.begin() as c:
            if c.execute(text("""SELECT 1 FROM ml.alarmas WHERE NOT atendida AND tipo = :tipo AND mensaje = :mensaje
                                 AND creada_en > now() - interval '7 days'"""), {"tipo": tipo, "mensaje": mensaje}).first():
                return False
            c.execute(text("""
                INSERT INTO ml.alarmas (tipo, severidad, modelo_id, ciudad, mercado, producto, mensaje, detalle)
                VALUES (:tipo, :severidad, :modelo_id, :ciudad, :mercado, :producto, :mensaje, CAST(:detalle AS jsonb))
            """), {"tipo": tipo, "severidad": severidad, "mensaje": mensaje, "modelo_id": datos.get("modelo_id"),
                   "ciudad": datos.get("ciudad"), "mercado": datos.get("mercado"), "producto": datos.get("producto"),
                   "detalle": json.dumps(datos.get("detalle", {}), default=str)})
        return True
