"""基础设施单测：建库迁移、索引、探活、种子数据、配置注入。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app import config, database, security
from backend.app.models import Base, Category, Client, Tenant, User
from backend.app.services import seed


@pytest.fixture
def db_env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr(seed, "SessionLocal", Session)
    Base.metadata.create_all(engine)
    yield engine, Session
    engine.dispose()


def test_init_db_indexes_and_healthcheck(db_env):
    engine, _ = db_env
    assert database.check_db() is True
    database.init_db()
    names = {r[0] for r in engine.connect().execute(text(
        "SELECT name FROM sqlite_master WHERE type='index'"
    )).fetchall()}
    assert "ux_statements_client_name" in names
    assert "idx_tx_client_period" in names
    assert "idx_audit_tenant" in names
    assert Base.metadata.tables["users"].c.token_version is not None


def test_migrate_legacy_columns(db_env):
    engine, Session = db_env
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE tenants"))
        conn.execute(text("DROP TABLE users"))
        conn.execute(text(
            "CREATE TABLE tenants (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL,"
            " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        ))
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,"
            " username VARCHAR(32) NOT NULL, password_hash VARCHAR(128) NOT NULL,"
            " display_name VARCHAR(100) NOT NULL, role VARCHAR(20) NOT NULL,"
            " status VARCHAR(20) NOT NULL, must_change_password BOOLEAN NOT NULL,"
            " last_login_at TIMESTAMP, failed_attempts INTEGER NOT NULL, locked_until TIMESTAMP,"
            " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        ))
    database.init_db()
    cols = {c["name"] for c in database.inspect(engine).get_columns("users")}
    assert {"token_version"} <= cols


def test_check_db_failure(db_env, monkeypatch):
    engine, _ = db_env
    monkeypatch.setattr(database, "engine", create_engine("postgresql+psycopg2://u:p@127.0.0.1:1/x"))
    assert database.check_db() is False


def test_seed_defaults(db_env, monkeypatch):
    _, Session = db_env
    monkeypatch.setattr(config, "SEED_ADMIN_PASSWORD", "Seed@2026x")
    seed.seed_defaults()
    db = Session()
    assert db.query(Tenant).count() == 1
    assert db.query(Client).count() == 1
    admin = db.query(User).filter(User.username == "admin").one()
    assert admin.must_change_password is True
    assert security.verify_password("Seed@2026x", admin.password_hash)
    assert db.query(Category).count() == len(seed.DEFAULT_CATEGORIES)
    db.close()

    # 二次调用幂等
    seed.seed_defaults()
    db = Session()
    assert db.query(Tenant).count() == 1
    db.close()


def test_seed_random_password_written(tmp_path, db_env, monkeypatch):
    _, Session = db_env
    monkeypatch.setattr(config, "SEED_ADMIN_PASSWORD", "")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    seed.seed_defaults()
    secret = tmp_path / ".seed_password"
    assert secret.exists() and len(secret.read_text(encoding="utf-8")) > 8
    db = Session()
    admin = db.query(User).filter(User.username == "admin").one()
    assert security.verify_password(secret.read_text(encoding="utf-8"), admin.password_hash)
    db.close()


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "512")
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example, https://b.example")
    monkeypatch.setenv("LLM_BASE_URL", "http://ollama:11434/")
    monkeypatch.setenv("TEMPLATE_SIMILARITY", "0.97")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    import importlib
    reloaded = importlib.reload(config)
    assert reloaded.MAX_UPLOAD_BYTES == 512
    assert reloaded.CORS_ORIGINS == ["https://a.example", "https://b.example"]
    assert reloaded.LLM_BASE_URL == "http://ollama:11434"
    assert reloaded.TEMPLATE_SIMILARITY == 0.97
    assert reloaded.LOG_LEVEL == "DEBUG"
    # 恢复模块状态，避免污染其他测试
    monkeypatch.undo()
    importlib.reload(config)
