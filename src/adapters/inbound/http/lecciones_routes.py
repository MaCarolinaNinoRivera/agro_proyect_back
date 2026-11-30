from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text

from src.adapters.inbound.http.dependencies import obtener_usuario_id_actual
from src.adapters.outbound.database.connection import get_engine
from src.domain.lecciones import Leccion

router = APIRouter(prefix="/api/v1/lecciones", tags=["Lecciones"])

@router.get("/vistas", status_code=status.HTTP_200_OK)
def lecciones_vistas(usuario_id: str = Depends(obtener_usuario_id_actual)):
    """Las lecciones que el usuario ya vio: el front no las vuelve a mostrar."""
    with get_engine().connect() as conexion:
        filas = conexion.execute(text(
            "SELECT clave FROM inventario.lecciones_vistas WHERE usuario_id = :u ORDER BY vista_en;"
        ), {"u": usuario_id}).fetchall()
    return {"vistas": [f[0] for f in filas], "todas": [l.value for l in Leccion]}

@router.post("/{clave}/vista", status_code=status.HTTP_200_OK)
def marcar_vista(clave: str, usuario_id: str = Depends(obtener_usuario_id_actual)):
    """Marca la lección como vista. Si ya lo estaba, no pasa nada (nueva = false)."""
    try:
        leccion = Leccion.desde_texto(clave)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    with get_engine().begin() as conexion:
        nueva = conexion.execute(text("""
            INSERT INTO inventario.lecciones_vistas (usuario_id, clave) VALUES (:u, :clave)
            ON CONFLICT (usuario_id, clave) DO NOTHING;
        """), {"u": usuario_id, "clave": leccion.value}).rowcount > 0
    return {"clave": leccion.value, "nueva": nueva}

@router.delete("/vistas", status_code=status.HTTP_200_OK)
def reiniciar_lecciones(usuario_id: str = Depends(obtener_usuario_id_actual)):
    """Para volver a ver todas las lecciones (en el piloto o en una demostración)."""
    with get_engine().begin() as conexion:
        borradas = conexion.execute(text(
            "DELETE FROM inventario.lecciones_vistas WHERE usuario_id = :u;"
        ), {"u": usuario_id}).rowcount
    return {"reiniciadas": borradas}
