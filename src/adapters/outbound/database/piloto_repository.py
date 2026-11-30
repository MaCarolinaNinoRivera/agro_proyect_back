from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Set

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.adapters.outbound.database.connection import get_engine

_NOMBRE = "COALESCE(to_jsonb(u)->>'nombre', to_jsonb(u)->>'nombre_completo', '')"
_CORREO = "COALESCE(to_jsonb(u)->>'email', to_jsonb(u)->>'correo', '')"

class PostgresPilotoRepository:
    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def cohortes(self) -> List[dict]:
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT k.id, k.nombre, k.fecha_inicio, k.semanas, k.meta_pct, k.notas,
                       COUNT(p.usuario_id) FILTER (WHERE p.retirado_en IS NULL) AS participantes
                FROM inventario.piloto_cohortes k
                LEFT JOIN inventario.piloto_participantes p ON p.cohorte_id = k.id
                GROUP BY k.id ORDER BY k.fecha_inicio DESC;
            """)).fetchall()
        return [{"id": f[0], "nombre": f[1], "fecha_inicio": f[2], "semanas": f[3], "meta_pct": float(f[4]),
                 "notas": f[5], "participantes": f[6]} for f in filas]

    def cohorte(self, cohorte_id: int) -> Optional[dict]:
        return next((k for k in self.cohortes() if k["id"] == cohorte_id), None)

    def crear_cohorte(self, nombre: str, fecha_inicio: date, semanas: int, meta_pct: float, notas: Optional[str]) -> int:
        with self.engine.begin() as c:
            return c.execute(text("""
                INSERT INTO inventario.piloto_cohortes (nombre, fecha_inicio, semanas, meta_pct, notas)
                VALUES (:nombre, :inicio, :semanas, :meta, :notas) RETURNING id;
            """), {"nombre": nombre, "inicio": fecha_inicio, "semanas": semanas, "meta": meta_pct, "notas": notas}).scalar()

    def buscar_usuarios(self, texto_busqueda: str, limite: int = 10) -> List[dict]:
        with self.engine.connect() as c:
            filas = c.execute(text(f"""
                SELECT u.id, {_NOMBRE} AS nombre, {_CORREO} AS correo FROM seguridad.usuarios u
                WHERE {_NOMBRE} ILIKE :q OR {_CORREO} ILIKE :q
                ORDER BY 2 LIMIT :limite;
            """), {"q": f"%{texto_busqueda.strip()}%", "limite": limite}).fetchall()
        return [{"usuario_id": str(f[0]), "nombre": f[1], "correo": f[2]} for f in filas]

    def agregar(self, cohorte_id: int, usuario_id: str, municipio: Optional[str], unido_en: date) -> None:
        """Si ya estaba (o se había retirado), vuelve a quedar activo."""
        with self.engine.begin() as c:
            c.execute(text("""
                INSERT INTO inventario.piloto_participantes (cohorte_id, usuario_id, municipio, unido_en)
                VALUES (:k, :u, :municipio, :unido)
                ON CONFLICT (cohorte_id, usuario_id) DO UPDATE
                SET retirado_en = NULL, motivo_retiro = NULL,
                    municipio = COALESCE(EXCLUDED.municipio, inventario.piloto_participantes.municipio);
            """), {"k": cohorte_id, "u": usuario_id, "municipio": municipio, "unido": unido_en})

    def retirar(self, cohorte_id: int, usuario_id: str, motivo: Optional[str], retirado_en: date) -> bool:
        with self.engine.begin() as c:
            return c.execute(text("""
                UPDATE inventario.piloto_participantes SET retirado_en = :fecha, motivo_retiro = :motivo
                WHERE cohorte_id = :k AND usuario_id = :u AND retirado_en IS NULL;
            """), {"k": cohorte_id, "u": usuario_id, "motivo": motivo, "fecha": retirado_en}).rowcount > 0

    def participantes(self, cohorte_id: int) -> List[dict]:
        """Con lo que ayuda a entender a quien se cae: lecciones vistas, alertas atendidas y su último registro."""
        with self.engine.connect() as c:
            filas = c.execute(text(f"""
                SELECT p.usuario_id, {_NOMBRE}, {_CORREO}, p.municipio, p.unido_en, p.retirado_en, p.motivo_retiro,
                       (SELECT COUNT(*) FROM inventario.lecciones_vistas v WHERE v.usuario_id = p.usuario_id),
                       (SELECT COUNT(*) FROM inventario.alertas a WHERE a.usuario_id = p.usuario_id AND a.atendida_en IS NOT NULL),
                       (SELECT COUNT(*) FROM inventario.alertas a WHERE a.usuario_id = p.usuario_id),
                       GREATEST(
                           (SELECT MAX(g.creado_en) FROM inventario.gastos g WHERE g.usuario_id = p.usuario_id AND g.anulado_en IS NULL),
                           (SELECT MAX(m.creado_en) FROM inventario.movimientos_inventario m
                            WHERE m.usuario_id = p.usuario_id AND m.anulado_en IS NULL)
                       )
                FROM inventario.piloto_participantes p
                JOIN seguridad.usuarios u ON u.id = p.usuario_id
                WHERE p.cohorte_id = :k
                ORDER BY 2;
            """), {"k": cohorte_id}).fetchall()
        return [{"usuario_id": str(f[0]), "nombre": f[1], "correo": f[2], "municipio": f[3], "unido_en": f[4],
                 "retirado_en": f[5], "motivo_retiro": f[6], "lecciones_vistas": f[7], "alertas_atendidas": f[8],
                 "alertas": f[9], "ultimo_registro": f[10]} for f in filas]

    def actividad(self, usuarios: List[str], desde: date, hasta: date) -> Dict[str, Set[date]]:
        """
        Días (hora de Colombia) en que cada usuario registró un gasto o una venta vigente.
        Cuenta cuándo lo registró en la app, no la fecha que le puso al gasto.
        """
        if not usuarios:
            return {}
        with self.engine.connect() as c:
            filas = c.execute(text("""
                SELECT usuario_id, (creado_en AT TIME ZONE 'America/Bogota')::date AS dia
                FROM inventario.gastos
                WHERE usuario_id = ANY(CAST(:u AS uuid[])) AND anulado_en IS NULL
                  AND (creado_en AT TIME ZONE 'America/Bogota')::date BETWEEN :desde AND :hasta
                UNION
                SELECT usuario_id, (creado_en AT TIME ZONE 'America/Bogota')::date
                FROM inventario.movimientos_inventario
                WHERE usuario_id = ANY(CAST(:u AS uuid[])) AND anulado_en IS NULL
                  AND tipo_movimiento = 'SALIDA' AND motivo_movimiento = 'VENTA'
                  AND (creado_en AT TIME ZONE 'America/Bogota')::date BETWEEN :desde AND :hasta;
            """), {"u": usuarios, "desde": desde, "hasta": hasta}).fetchall()
        dias: Dict[str, Set[date]] = defaultdict(set)
        for usuario, dia in filas:
            dias[str(usuario)].add(dia)
        return dict(dias)
