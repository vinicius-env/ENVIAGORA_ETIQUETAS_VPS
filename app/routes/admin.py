import secrets
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from .. import models
from ..database import get_db
from ..deps import require_admin
from ..schemas import ApiKeyOut, CreatedApiKeyResponse, UserCreate, UserOut
from ..security import get_password_hash
from passlib.context import CryptContext

api_pwd = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: models.User = Depends(require_admin)):
    return db.query(models.User).order_by(models.User.created_at.desc()).all()


@router.post("/users", response_model=UserOut)
def create_user(payload: UserCreate, db: Session = Depends(get_db), _: models.User = Depends(require_admin)):
    existing = db.query(models.User).filter(models.User.username == payload.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="Usuário já existe")
    user = models.User(
        username=payload.username,
        full_name=payload.full_name,
        password_hash=get_password_hash(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/api-keys", response_model=CreatedApiKeyResponse)
def create_api_key(name: str, db: Session = Depends(get_db), current_user: models.User = Depends(require_admin)):
    raw_key = f"eg_{secrets.token_urlsafe(24)}"
    item = models.ApiKey(name=name, key_hash=api_pwd.hash(raw_key), user_id=current_user.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"api_key": raw_key, "item": item}


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_api_keys(db: Session = Depends(get_db), _: models.User = Depends(require_admin)):
    return db.query(models.ApiKey).order_by(models.ApiKey.created_at.desc()).all()
