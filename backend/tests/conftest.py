"""共享测试夹具：每例独立内存 SQLite，挂载全部路由，覆盖租户隔离场景。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from backend.app import security  # noqa: E402
from backend.app.database import Base, get_db  # noqa: E402
from backend.app.models import (  # noqa: E402
    BankAccount, Category, Client, Statement, Tenant, User,
)
from backend.app.routers import (  # noqa: E402
    audit, auth, bank_accounts, clients, reports, review, rules,
    statements, transactions, users,
)

PASSWORD = "Pass@2026x"
ROUTERS = [
    audit.router, auth.router, users.router, clients.router,
    bank_accounts.router, statements.router, transactions.router,
    review.router, rules.router, reports.router,
]


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    Base.metadata.create_all(engine)

    db = Session()
    t1 = Tenant(name="租户甲")
    t2 = Tenant(name="租户乙")
    db.add_all([t1, t2])
    db.flush()
    users = {}
    for tenant, prefix in ((t1, "a"), (t2, "b")):
        for role in ("admin", "operator", "viewer"):
            u = User(
                tenant_id=tenant.id, username=f"{prefix}_{role}",
                password_hash=security.hash_password(PASSWORD),
                display_name=f"{prefix}{role}", role=role,
                must_change_password=False, token_version=0,
            )
            db.add(u)
            users[(tenant.id, role)] = u
    db.flush()
    c1 = Client(tenant_id=t1.id, name="客户甲")
    c2 = Client(tenant_id=t2.id, name="客户乙")
    db.add_all([c1, c2])
    db.flush()
    acc = BankAccount(
        tenant_id=t1.id, client_id=c1.id, kind="bank",
        bank_name="工商银行", account_no="6222***1234", opening_balance="50000.00",
    )
    db.add(acc)
    for keywords, category in (("房租,租金", "房租物业"), ("货款,服务费", "主营业务收入")):
        db.add(Category(tenant_id=t1.id, keywords=keywords, category=category, priority="高"))
    db.commit()
    ids = dict(t1=t1.id, t2=t2.id, c1=c1.id, c2=c2.id, acc=acc.id)
    db.close()

    app = FastAPI()
    for router in ROUTERS:
        app.include_router(router, prefix="/api/v1")

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    # 后台解析任务用独立 SessionLocal：测试时改指向内存库，否则看不到刚上传的账单
    monkeypatch.setattr(statements, "SessionLocal", Session)
    client = TestClient(app)

    def login(tenant_id, role):
        username = f"a_{role}" if tenant_id == t1.id else f"b_{role}"
        r = client.post(
            "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
        )
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    yield SimpleNamespace(
        engine=engine, Session=Session, client=client, ids=ids,
        login=login, t1=t1.id, t2=t2.id, c1=c1.id, c2=c2.id,
        acc=acc.id, password=PASSWORD,
    )
    engine.dispose()
