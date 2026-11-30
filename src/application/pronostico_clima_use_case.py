from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from src.application.agregacion_pronostico import agregar_por_dia
from src.ports.outbound.pronostico_meteorologico_port import PasoNoDisponible, PronosticoMeteorologicoPort

logger = logging.getLogger(__name__)

PASOS_H = list(range(3, 181, 3))
PASO_FINAL_H = PASOS_H[-1]

RETRASO_PUBLICACION = timedelta(hours=4, minutes=30)
MAXIMOS_INTENTOS = 8
HORAS_PARA_ALARMA = 20
DIAS_RETENCION_GRIB = 2

def corrida_esperada(ahora: datetime) -> datetime:
    """La corrida más reciente (00 o 12 UTC) que ya debería estar publicada completa."""
    referencia = ahora.astimezone(timezone.utc) - RETRASO_PUBLICACION
    return referencia.replace(hour=0 if referencia.hour < 12 else 12, minute=0, second=0, microsecond=0)

class PronosticoClimaUseCase:
    def __init__(self, repo, fuente: PronosticoMeteorologicoPort):
        self.repo = repo
        self.fuente = fuente
        self.modelo = fuente.modelo

    def revisar(self, ahora: Optional[datetime] = None) -> Dict[str, Any]:
        ahora = ahora or datetime.now(timezone.utc)
        corrida = corrida_esperada(ahora)
        ejecucion = self.repo.obtener_ejecucion(self.modelo, corrida)

        if ejecucion and ejecucion["estado"] == "ok":
            resultado = {"accion": "ya_procesada", "corrida": corrida}
        elif ejecucion and ejecucion["intentos"] >= MAXIMOS_INTENTOS:
            resultado = {"accion": "sin_mas_intentos", "corrida": corrida, "estado": ejecucion["estado"]}
        elif not self.fuente.disponible(corrida, PASO_FINAL_H):
            self.repo.registrar_espera(self.modelo, corrida, {"motivo": f"f{PASO_FINAL_H:03d} aún no publicado"})
            resultado = {"accion": "esperando", "corrida": corrida}
        else:
            resultado = self.procesar(corrida)

        self.vigilar(ahora)
        self.fuente.limpiar(DIAS_RETENCION_GRIB)
        return resultado

    def procesar(self, corrida: datetime, horas: int = PASO_FINAL_H) -> Dict[str, Any]:
        """
        Descarga, agrega y guarda una corrida. Sirve también para reprocesar una a mano.
        `horas` menor que 180 sirve para rellenar el pasado: para validar basta con los primeros días.
        """
        pasos = [p for p in PASOS_H if p <= horas]
        inicio = time.monotonic()
        self.repo.iniciar(self.modelo, corrida)
        try:
            municipios = self.repo.municipios_con_altitud()
            if not municipios:
                raise RuntimeError("geo.municipios está vacía: carga primero el DIVIPOLA.")
            puntos = [(c, lat, lon) for c, lat, lon, _ in municipios]
            altitudes = {c: alt for c, _, _, alt in municipios}

            campos = self.fuente.leer_corrida(corrida, [0] + pasos, puntos)
            filas, diagnostico = agregar_por_dia(corrida, campos, altitudes)
            if not filas:
                raise RuntimeError(f"Ningún día quedó completo: {diagnostico['dias_descartados']}")
            sin_altitud = sorted({f["codigo_divipola"] for f in filas if f["ajuste_altitud_c"] is None})

            self.repo.guardar_pronostico(self.modelo, corrida, filas)
            datos = {
                "pasos_leidos": len(pasos) + 1,
                "municipios": len(municipios),
                "dias": diagnostico["dias_guardados"],
                "filas": len(filas),
                "duracion_s": round(time.monotonic() - inicio, 1),
                "detalle": {
                    "horas": horas,
                    "dias_descartados": diagnostico["dias_descartados"],
                    "municipios_sin_correccion_altitud": sin_altitud[:20],
                },
            }
            self.repo.terminar(self.modelo, corrida, "ok", datos)
            logger.info("Pronóstico %s %s: %s municipios × %s días en %s s",
                        self.modelo, corrida.isoformat(), len(municipios), datos["dias"], datos["duracion_s"])
            return {"accion": "procesada", "corrida": corrida, **datos}
        except PasoNoDisponible as exc:
            self.repo.terminar(self.modelo, corrida, "esperando",
                               {"duracion_s": round(time.monotonic() - inicio, 1), "error": str(exc)})
            return {"accion": "esperando", "corrida": corrida, "motivo": str(exc)}
        except Exception as exc:
            logger.exception("Falló el pronóstico %s %s", self.modelo, corrida)
            self.repo.terminar(self.modelo, corrida, "error",
                               {"duracion_s": round(time.monotonic() - inicio, 1), "error": str(exc)})
            self.repo.abrir_alarma(
                "corrida_fallida", "aviso",
                f"Falló el procesamiento de la corrida {corrida:%Y-%m-%d %H} UTC: {exc}",
                {"corrida": corrida.isoformat()},
            )
            return {"accion": "error", "corrida": corrida, "error": str(exc)}

    def vigilar(self, ahora: datetime) -> None:
        ultima = self.repo.ultima_corrida_ok(self.modelo)
        horas = (ahora - ultima).total_seconds() / 3600 if ultima else None

        if ultima is not None and horas <= HORAS_PARA_ALARMA:
            self.repo.resolver_alarmas(["corrida_atrasada", "corrida_fallida"])
            return
        if self.repo.alarma_atendida_desde("corrida_atrasada", ultima):
            return
        mensaje = (
            "Todavía no hay ningún pronóstico procesado."
            if ultima is None else
            f"El pronóstico del tiempo está atrasado: la última corrida buena es de "
            f"{ultima:%Y-%m-%d %H} UTC (hace {horas:.0f} horas). Las alertas de clima usan datos viejos."
        )
        self.repo.abrir_alarma("corrida_atrasada", "grave", mensaje,
                               {"ultima_corrida_ok": ultima.isoformat() if ultima else None,
                                "horas": round(horas, 1) if horas is not None else None})
