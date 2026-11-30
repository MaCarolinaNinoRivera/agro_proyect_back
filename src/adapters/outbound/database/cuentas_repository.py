from datetime import date
from typing import List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from src.adapters.outbound.database.connection import get_engine
from src.domain.anulacion import YaAnulado
from src.domain.cuentas_entities import (
    FiadoConPagos,
    FiadoNuevo,
    FlujoMes,
    Persona,
    SaldoFiado,
    pesos,
    validar_abono,
)

ZONA_HORARIA = "America/Bogota"

_SQL_SALDO = """
    SELECT id, sentido, persona_id, persona_nombre, total, pagado_al_registrar, abonado,
           fecha, fecha_limite, nota, anulado_en
    FROM inventario.fiados_con_saldo
"""

def _a_saldo(fila) -> SaldoFiado:
    return SaldoFiado(
        id=fila[0],
        sentido=fila[1],
        persona_id=fila[2],
        persona_nombre=fila[3],
        total=float(fila[4]),
        pagado_al_registrar=float(fila[5]),
        abonado=float(fila[6]),
        fecha=fila[7],
        fecha_limite=fila[8],
        nota=fila[9],
        anulado=fila[10] is not None,
    )

def insertar_fiado(conexion: Connection, fiado: FiadoNuevo, persona_id: int) -> int:
    return conexion.execute(text("""
        INSERT INTO inventario.fiados
            (usuario_id, sentido, persona_id, pagado_al_registrar, fecha, fecha_limite, nota)
        VALUES (:usuario_id, :sentido, :persona_id, :pagado, :fecha, :fecha_limite, :nota)
        RETURNING id;
    """), {
        "usuario_id": fiado.usuario_id,
        "sentido": fiado.sentido,
        "persona_id": persona_id,
        "pagado": fiado.pagado_ahora,
        "fecha": fiado.fecha,
        "fecha_limite": fiado.fecha_limite,
        "nota": fiado.nota,
    }).scalar_one()

def ajustar_fiado_tras_anular(conexion: Connection, fiado_id: int, anulado_por: str, motivo: str) -> None:
    """
    Después de anular una venta o un gasto fiado, dentro de la misma transacción:
    - si el fiado se quedó sin registros y nadie ha abonado, se anula con ellos;
    - si ya hay abonos (o lo pagado supera lo que queda), se lanza FiadoConPagos y
      la transacción completa se deshace: primero hay que anular esos abonos.
    """
    conexion.execute(text("SELECT id FROM inventario.fiados WHERE id = :id FOR UPDATE;"), {"id": fiado_id})
    fila = conexion.execute(text("""
        SELECT total, pagado_al_registrar, abonado, anulado_en
        FROM inventario.fiados_con_saldo WHERE id = :id;
    """), {"id": fiado_id}).fetchone()
    if not fila or fila[3] is not None:
        return
    total, pagado, abonado = float(fila[0]), float(fila[1]), float(fila[2])

    if total <= 0:
        if abonado > 0:
            raise FiadoConPagos(
                f"Esta deuda ya tiene abonos por {pesos(abonado)}. Anula primero esos abonos "
                "en «Mis cuentas» y luego anula el registro."
            )
        conexion.execute(text("""
            UPDATE inventario.fiados
            SET anulado_en = CURRENT_TIMESTAMP, anulado_por = :por, motivo_anulacion = :motivo
            WHERE id = :id;
        """), {"id": fiado_id, "por": anulado_por, "motivo": f"Se anuló su registro: {motivo}"[:200]})
    elif total < pagado + abonado:
        raise FiadoConPagos(
            f"De esta deuda ya se pagaron {pesos(pagado + abonado)} y quedaría en {pesos(total)}. "
            "Anula primero los abonos que sobren."
        )

class PostgresCuentasRepository:
    """Tablas inventario.personas, inventario.fiados e inventario.abonos."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or get_engine()

    def persona(self, usuario_id: str, nombre: str) -> Persona:
        """La persona con ese nombre (sin importar mayúsculas ni espacios); si no existe, la crea."""
        with self.engine.begin() as conexion:
            fila = conexion.execute(text("""
                INSERT INTO inventario.personas (usuario_id, nombre) VALUES (:u, :nombre)
                ON CONFLICT (usuario_id, lower(btrim(nombre)))
                    DO UPDATE SET nombre = inventario.personas.nombre
                RETURNING id, nombre, telefono;
            """), {"u": usuario_id, "nombre": nombre}).fetchone()
        return Persona(id=fila[0], usuario_id=usuario_id, nombre=fila[1], telefono=fila[2])

    def listar_personas(self, usuario_id: str) -> List[dict]:
        """Para sugerir nombres al vender o gastar fiado: las de deudas recientes primero."""
        with self.engine.connect() as conexion:
            filas = conexion.execute(text("""
                SELECT p.id, p.nombre, p.telefono, MAX(f.creado_en) AS ultimo
                FROM inventario.personas p
                LEFT JOIN inventario.fiados f ON f.persona_id = p.id AND f.anulado_en IS NULL
                WHERE p.usuario_id = :u
                GROUP BY p.id
                ORDER BY ultimo DESC NULLS LAST, p.nombre;
            """), {"u": usuario_id}).fetchall()
        return [{"id": f[0], "nombre": f[1], "telefono": f[2]} for f in filas]

    def saldos(
        self,
        usuario_id: str,
        sentido: Optional[str] = None,
        solo_pendientes: bool = True,
        persona_id: Optional[int] = None,
    ) -> List[SaldoFiado]:
        condiciones = ["usuario_id = :u", "anulado_en IS NULL"]
        params: dict = {"u": usuario_id}
        if sentido:
            condiciones.append("sentido = :sentido")
            params["sentido"] = sentido
        if solo_pendientes:
            condiciones.append("saldo > 0")
        if persona_id:
            condiciones.append("persona_id = :persona_id")
            params["persona_id"] = persona_id
        query = text(
            _SQL_SALDO + f" WHERE {' AND '.join(condiciones)}"
            " ORDER BY fecha_limite NULLS LAST, fecha, id;"
        )
        with self.engine.connect() as conexion:
            return [_a_saldo(f) for f in conexion.execute(query, params)]

    def saldo(self, fiado_id: int, usuario_id: str) -> Optional[SaldoFiado]:
        """Incluye anulados."""
        with self.engine.connect() as conexion:
            fila = conexion.execute(
                text(_SQL_SALDO + " WHERE id = :id AND usuario_id = :u;"), {"id": fiado_id, "u": usuario_id}
            ).fetchone()
        return _a_saldo(fila) if fila else None

    def registros(self, fiado_id: int, usuario_id: str) -> dict:
        """La venta o los gastos del fiado, y sus abonos (también los anulados, marcados)."""
        params = {"id": fiado_id, "u": usuario_id}
        with self.engine.connect() as conexion:
            ventas = conexion.execute(text("""
                SELECT m.id, m.creado_en, p.nombre, p.unidad_medida, m.cantidad, m.precio_unitario, m.valor_total
                FROM inventario.movimientos_completos m
                JOIN inventario.productos p ON p.id = m.producto_id
                JOIN inventario.fiados f ON f.id = m.fiado_id
                WHERE m.fiado_id = :id AND f.usuario_id = :u AND m.anulado_en IS NULL
                ORDER BY m.creado_en;
            """), params).fetchall()
            gastos = conexion.execute(text("""
                SELECT g.id, g.fecha, g.categoria, COALESCE(i.nombre, g.concepto), g.cantidad,
                       g.precio_unitario, g.valor_total
                FROM inventario.gastos g
                LEFT JOIN inventario.insumos i ON i.id = g.insumo_id
                WHERE g.fiado_id = :id AND g.usuario_id = :u AND g.anulado_en IS NULL
                ORDER BY g.fecha, g.id;
            """), params).fetchall()
            abonos = conexion.execute(text("""
                SELECT a.id, a.fecha, a.valor, a.nota, a.anulado_en, a.motivo_anulacion
                FROM inventario.abonos a
                WHERE a.fiado_id = :id AND a.usuario_id = :u
                ORDER BY a.fecha, a.id;
            """), params).fetchall()
        return {
            "ventas": [
                {"id": f[0], "fecha": str(f[1])[:10], "producto": f[2], "unidad": f[3],
                 "cantidad": float(f[4]), "precio_unitario": float(f[5]) if f[5] is not None else None,
                 "valor_total": float(f[6]) if f[6] is not None else None}
                for f in ventas
            ],
            "gastos": [
                {"id": f[0], "fecha": str(f[1]), "categoria": f[2], "concepto": f[3],
                 "cantidad": float(f[4]), "precio_unitario": float(f[5]),
                 "valor_total": float(f[6]) if f[6] is not None else None}
                for f in gastos
            ],
            "abonos": [
                {"id": f[0], "fecha": str(f[1]), "valor": float(f[2]), "nota": f[3],
                 "anulado": f[4] is not None, "motivo_anulacion": f[5]}
                for f in abonos
            ],
        }

    def registrar_abono(
        self, usuario_id: str, fiado_id: int, valor: float, fecha: date, nota: Optional[str]
    ) -> Optional[Tuple[dict, SaldoFiado]]:
        """
        Con el fiado bloqueado: calcula el saldo, valida que el abono no lo pase y lo guarda.
        Dos abonos al mismo tiempo no pueden pasarse del saldo. None si el fiado no existe.
        """
        with self.engine.begin() as conexion:
            existe = conexion.execute(text("""
                SELECT id FROM inventario.fiados
                WHERE id = :id AND usuario_id = :u AND anulado_en IS NULL
                FOR UPDATE;
            """), {"id": fiado_id, "u": usuario_id}).fetchone()
            if not existe:
                return None
            antes = _a_saldo(conexion.execute(text(_SQL_SALDO + " WHERE id = :id;"), {"id": fiado_id}).fetchone())
            if fecha < antes.fecha:
                raise ValueError("El abono no puede ser de antes de la venta o el gasto.")
            valor = validar_abono(valor, antes.saldo)
            fila = conexion.execute(text("""
                INSERT INTO inventario.abonos (fiado_id, usuario_id, valor, fecha, nota)
                VALUES (:fiado_id, :u, :valor, :fecha, :nota)
                RETURNING id, fecha, valor, nota;
            """), {"fiado_id": fiado_id, "u": usuario_id, "valor": valor, "fecha": fecha,
                   "nota": (nota or "").strip()[:200] or None}).fetchone()
            despues = _a_saldo(conexion.execute(text(_SQL_SALDO + " WHERE id = :id;"), {"id": fiado_id}).fetchone())
        abono = {"id": fila[0], "fecha": str(fila[1]), "valor": float(fila[2]), "nota": fila[3]}
        return abono, despues

    def anular_abono(self, usuario_id: str, abono_id: int, motivo: str) -> Optional[SaldoFiado]:
        """Devuelve el saldo del fiado después de anular; None si el abono no existe."""
        params = {"id": abono_id, "u": usuario_id, "motivo": motivo}
        with self.engine.begin() as conexion:
            fila = conexion.execute(text("""
                UPDATE inventario.abonos
                SET anulado_en = CURRENT_TIMESTAMP, anulado_por = :u, motivo_anulacion = :motivo
                WHERE id = :id AND usuario_id = :u AND anulado_en IS NULL
                RETURNING fiado_id;
            """), params).fetchone()
            if not fila:
                existe = conexion.execute(text(
                    "SELECT 1 FROM inventario.abonos WHERE id = :id AND usuario_id = :u;"
                ), params).fetchone()
                if existe:
                    raise YaAnulado("Este abono")
                return None
            saldo = conexion.execute(text(_SQL_SALDO + " WHERE id = :id;"), {"id": fila[0]}).fetchone()
        return _a_saldo(saldo)

    def flujo(self, usuario_id: str, desde: date, hasta: date) -> FlujoMes:
        """
        La plata que se movió entre dos fechas (inclusive):
        entró = ventas de contado + lo pagado al vender fiado + abonos que me hicieron
        salió = gastos de contado + lo pagado al comprar fiado + abonos que hice
        Una venta fiada no entra entera el día que se vende: entra a medida que la pagan.
        """
        params = {"u": usuario_id, "desde": desde, "hasta": hasta, "zona": ZONA_HORARIA}
        with self.engine.connect() as conexion:
            fila = conexion.execute(text("""
                WITH ventas AS (
                    SELECT
                        COALESCE(SUM(m.valor_total) FILTER (WHERE m.fiado_id IS NULL), 0) AS contado,
                        COUNT(*) FILTER (WHERE m.valor_total IS NULL)                     AS sin_precio
                    FROM inventario.movimientos_completos m
                    WHERE m.usuario_id = :u AND m.anulado_en IS NULL
                      AND m.tipo_movimiento = 'SALIDA' AND m.motivo_movimiento = 'VENTA'
                      AND (m.creado_en AT TIME ZONE :zona)::date BETWEEN :desde AND :hasta
                ),
                gastos AS (
                    SELECT
                        COALESCE(SUM(g.valor_total), 0)                                  AS contado,
                        COALESCE(SUM(g.valor_total) FILTER (WHERE g.categoria = 'CASA'), 0) AS casa
                    FROM inventario.gastos g
                    WHERE g.usuario_id = :u AND g.anulado_en IS NULL AND g.fiado_id IS NULL
                      AND g.fecha BETWEEN :desde AND :hasta
                ),
                pagos_fiados AS (
                    -- lo pagado al registrar (el día del fiado) y cada abono (el día del abono)
                    SELECT f.sentido, f.pagado_al_registrar AS valor, f.id AS fiado_id
                    FROM inventario.fiados f
                    WHERE f.usuario_id = :u AND f.anulado_en IS NULL
                      AND f.fecha BETWEEN :desde AND :hasta AND f.pagado_al_registrar > 0
                    UNION ALL
                    SELECT f.sentido, a.valor, f.id
                    FROM inventario.abonos a
                    JOIN inventario.fiados f ON f.id = a.fiado_id
                    WHERE a.usuario_id = :u AND a.anulado_en IS NULL AND f.anulado_en IS NULL
                      AND a.fecha BETWEEN :desde AND :hasta
                )
                SELECT
                    v.contado, v.sin_precio, g.contado, g.casa,
                    COALESCE((SELECT SUM(valor) FROM pagos_fiados WHERE sentido = 'ME_DEBEN'), 0),
                    COALESCE((SELECT SUM(valor) FROM pagos_fiados WHERE sentido = 'DEBO'), 0),
                    COALESCE((SELECT SUM(p.valor) FROM pagos_fiados p
                              WHERE p.sentido = 'DEBO' AND EXISTS (
                                  SELECT 1 FROM inventario.gastos gc
                                  WHERE gc.fiado_id = p.fiado_id AND gc.categoria = 'CASA')), 0)
                FROM ventas v, gastos g;
            """), params).fetchone()
        ventas_contado, sin_precio, gastos_contado, gastos_casa, cobrado, pagado, pagado_casa = fila
        return FlujoMes(
            entro=round(float(ventas_contado) + float(cobrado), 2),
            salio=round(float(gastos_contado) + float(pagado), 2),
            salio_casa=round(float(gastos_casa) + float(pagado_casa), 2),
            ventas_sin_precio=int(sin_precio),
        )
