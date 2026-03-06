import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from io import BytesIO

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["UPLOAD_DIR"] = "./test_uploads"
os.environ["EXPORT_DIR"] = "./test_exports"
os.environ["DEFAULT_ADMIN_USERNAME"] = "admin"
os.environ["DEFAULT_ADMIN_PASSWORD"] = "admin123"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["REDIS_URL"] = "redis://localhost:6379/0"

from fastapi.testclient import TestClient
from app.main import app



def test_health():
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_login_page():
    with TestClient(app) as client:
        response = client.get("/login")
    assert response.status_code == 200
    assert "Enviagora Etiquetas" in response.text

def test_login_and_admin_users_page():
    with TestClient(app) as client:
        response = client.post("/auth/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        assert response.status_code == 302
        cookies = response.cookies
        page = client.get("/admin/panel", cookies=cookies)
        assert page.status_code == 200
        assert "Criar usuário" in page.text
