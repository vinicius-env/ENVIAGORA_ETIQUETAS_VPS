from sqlalchemy.orm import Session
from .database import Base, engine
from .config import get_settings
from . import models
from .security import get_password_hash


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def ensure_default_admin(db: Session) -> None:
    settings = get_settings()
    user = db.query(models.User).filter(models.User.username == settings.default_admin_username).first()
    if user:
        return
    admin = models.User(
        username=settings.default_admin_username,
        full_name="Administrador",
        password_hash=get_password_hash(settings.default_admin_password),
        role=models.UserRole.admin,
        is_active=True,
    )
    db.add(admin)
    db.commit()
