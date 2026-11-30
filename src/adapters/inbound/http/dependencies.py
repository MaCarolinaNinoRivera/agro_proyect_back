import os
from typing import List
from functools import lru_cache
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import jwt, JWTError
from sqlalchemy import text

from src.adapters.outbound.database.postgres_user_repository import PostgresUserRepository
from src.core.security import SECRET_KEY, ALGORITHM
from src.adapters.outbound.ai.gemini_vision_adapter import GeminiVisionAdapter
from src.adapters.outbound.ai.yolo_vision_adapter import YoloVisionAdapter
from src.adapters.outbound.market.sipsa_semanal_central_adapter import SipsaSemanalCentralAdapter

security_scheme = HTTPBearer()

def get_repository() -> PostgresUserRepository:
    return PostgresUserRepository()

def verificar_token_activo(credentials: HTTPAuthorizationCredentials = Depends(security_scheme)):
    """Valida el JWT y comprueba que su JTI sea el único activo para ese usuario."""
    credenciales_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"error": "No autorizado", "detalles": ["Token inválido, expirado o sesión cerrada."]},
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    token = credentials.credentials
    
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        jti: str = payload.get("jti")
        usuario_id: str = payload.get("sub")
        
        if not jti or not usuario_id:
            raise credenciales_exception
            
    except JWTError:
        raise credenciales_exception

    repo = get_repository()
    
    with repo.engine.connect() as connection:
        connection.execute(text("DELETE FROM seguridad.sesiones_activas WHERE token_expiracion < NOW();"))
        query = text("""
            SELECT id FROM seguridad.sesiones_activas 
            WHERE jti = :jti AND usuario_id = :usuario_id AND token_expiracion > NOW();
        """)
        result = connection.execute(query, {"jti": jti, "usuario_id": usuario_id}).fetchone()
        connection.commit()

        if not result:
            raise credenciales_exception

    return payload

def requerir_roles(roles_permitidos: List[str]):
    """
    Valida que el usuario autenticado posea uno de los nombres de rol permitidos.
    """
    def dependencia_roles(token_info: dict = Depends(verificar_token_activo)):
        usuario_rol = token_info.get("rol_nombre") 
        
        if usuario_rol not in roles_permitidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "Acceso denegado",
                    "detalles": [f"El rol '{usuario_rol}' no cuenta con los permisos necesarios para acceder a este recurso."]
                }
            )
        return token_info
    
    return dependencia_roles

def get_vision_adapter(db_engine):
    provider = os.getenv("VISION_PROVIDER", "gemini").lower()
    if provider == "yolo":
        return YoloVisionAdapter()
    else:
        return GeminiVisionAdapter(db_engine)

@lru_cache
def get_market_price_adapter() -> SipsaSemanalCentralAdapter:
    return SipsaSemanalCentralAdapter()

def obtener_usuario_id_actual(current_user: dict = Depends(verificar_token_activo)) -> str:
    """
    Dependencia reutilizable que extrae el 'sub' (usuario_id) del token JWT ya validado.
    """
    return current_user.get("sub")
