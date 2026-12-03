import pytest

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
