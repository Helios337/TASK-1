import pytest
from fastapi.testclient import TestClient

from app import config, db


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    with db.db() as connection:
        yield connection


@pytest.fixture()
def customer(conn):
    return db.create_customer(conn, "demo@lumen.shop", "Demo Customer")


@pytest.fixture()
def chat_client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-v1-" + "a" * 64)
    from app.main import app

    with TestClient(app) as client:
        yield client
