from datetime import datetime
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from .database import get_db
from . import models
from .security import decode_access_token
from passlib.context import CryptContext

api_pwd = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    token: str | None = Depends(oauth2_scheme),
):
    cookie_token = request.cookies.get("access_token")
    raw_token = cookie_token or token
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if raw_token.startswith("Bearer "):
        raw_token = raw_token[7:]
    try:
        payload = decode_access_token(raw_token)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido")
    username = payload.get("sub")
    user = db.query(models.User).filter(models.User.username == username, models.User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuário inválido")
    return user


def require_admin(current_user: models.User = Depends(get_current_user)):
    if current_user.role != models.UserRole.admin:
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores")
    return current_user


def get_api_key_user(
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="API key ausente")
    keys = db.query(models.ApiKey).filter(models.ApiKey.is_active.is_(True)).all()
    for item in keys:
        if api_pwd.verify(x_api_key, item.key_hash):
            item.last_used_at = datetime.utcnow()
            db.add(item)
            db.commit()
            return item.user
    raise HTTPException(status_code=401, detail="API key inválida")
