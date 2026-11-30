class ErrorAplicacion(Exception):
    """Error de negocio. status_code se usa al convertirlo en respuesta HTTP."""

    status_code = 400

    def __init__(self, detalle: str):
        super().__init__(detalle)
        self.detalle = detalle

class DatosInvalidos(ErrorAplicacion):
    """Los datos no cumplen una regla de negocio (cantidad negativa, rol inexistente...)."""
    status_code = 400

class OperacionFallida(ErrorAplicacion):
    """La operación no se pudo completar (ej. no se pudo eliminar)."""
    status_code = 400

class NoAutorizado(ErrorAplicacion):
    """Credenciales inválidas o token de recuperación no válido."""
    status_code = 401

class RecursoNoEncontrado(ErrorAplicacion):
    status_code = 404

class Conflicto(ErrorAplicacion):
    """El recurso ya existe (ej. correo ya registrado)."""
    status_code = 409

class ConfiguracionInvalida(ErrorAplicacion):
    """Falta configuración del sistema (ej. modelo de IA sin configurar)."""
    status_code = 500

class ServicioNoDisponible(ErrorAplicacion):
    """Un servicio externo necesario no está disponible (ej. correo)."""
    status_code = 503
