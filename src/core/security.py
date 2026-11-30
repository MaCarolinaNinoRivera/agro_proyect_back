from datetime import datetime, timedelta, timezone
from jose import jwt
from passlib.context import CryptContext
from src.core.secretos import obtener_secreto

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def _clave_jwt() -> str:
    """La clave que firma los tokens. Es obligatoria: sin ella, la API no arranca."""
    clave = obtener_secreto("JWT_SECRET_KEY")
    if len(clave) < 32 or clave == "tu_clave_secreta_super_segura_aqui":
        raise RuntimeError("JWT_SECRET_KEY es demasiado corta o es la de ejemplo: genera una nueva (mínimo 32 caracteres).")
    return clave

SECRET_KEY = _clave_jwt()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24

def verificar_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def obtener_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def crear_token_acceso(data: dict, expires_delta: timedelta | None = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt, expire
