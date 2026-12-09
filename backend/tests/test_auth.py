"""M1 认证与成员管理单测：使用隔离内存库，不触碰真实 backend/data 数据。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from backend.app import security  # noqa: E402
from backend.app.database import Base, get_db  # noqa: E402
from backend.app.models import Tenant, User  # noqa: E402
from backend.app.routers import auth, users  # noqa: E402

# StaticPool：所有连接共享同一个内存库（否则每个连接各自是空库）
engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

Base.metadata.create_all(bind=engine)

# 种子数据：一个机构 + admin（已完成改密）+ 一个普通成员
seed_db = TestingSession()
tenant = Tenant(name="测试机构")
seed_db.add(tenant)
seed_db.flush()
seed_db.add(
    User(
        tenant_id=tenant.id,
        username="admin",
        password_hash=security.hash_password("Admin@2026x"),
        display_name="管理员",
        role="admin",
    )
)
seed_db.add(
    User(
        tenant_id=tenant.id,
        username="operator1",
        password_hash=security.hash_password("Opera@2026x"),
        display_name="会计小王",
        role="operator",
    )
)
seed_db.commit()
TENANT_ID = tenant.id
seed_db.close()


def override_get_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()


app = FastAPI()
app.include_router(auth.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def _login(username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def _auth(token: str):
    return {"Authorization": f"Bearer {token}"}


def test_login_wrong_password_then_lockout():
    # 连错 5 次 → 锁定
    for i in range(5):
        r = _login("operator1", "wrong-pass")
        assert r.status_code == 401, f"第{i+1}次应 401，实际 {r.status_code}"
    r = _login("operator1", "wrong-pass")
    assert r.status_code == 423, f"第6次应 423 锁定，实际 {r.status_code}"
    # 锁定期间正确密码也被拒
    r = _login("operator1", "Opera@2026x")
    assert r.status_code == 423


def test_login_success_and_me():
    r = _login("admin", "Admin@2026x")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["token"] and data["must_change_password"] is False
    assert data["user"]["username"] == "admin"

    r = client.get("/api/v1/auth/me", headers=_auth(data["token"]))
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "admin"
    assert r.json()["tenant"]["id"] == TENANT_ID


def test_me_without_token_401():
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 401
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.token"})
    assert r.status_code == 401


def test_create_user_and_login():
    token = _login("admin", "Admin@2026x").json()["token"]
    h = _auth(token)

    # 用户名格式错误 / 重复 / 弱密码 / 非法角色
    r = client.post("/api/v1/users", headers=h, json={"username": "ab", "password": "Passw0rd9"})
    assert r.status_code == 422
    r = client.post("/api/v1/users", headers=h, json={"username": "admin", "password": "Passw0rd9"})
    assert r.status_code == 422
    r = client.post("/api/v1/users", headers=h, json={"username": "u2", "password": "short"})
    assert r.status_code == 422
    r = client.post("/api/v1/users", headers=h, json={"username": "u2", "password": "12345678"})
    assert r.status_code == 422  # 纯数字
    r = client.post("/api/v1/users", headers=h, json={"username": "u2", "role": "boss", "password": "Passw0rd9"})
    assert r.status_code == 422

    # 正常创建
    r = client.post(
        "/api/v1/users", headers=h,
        json={"username": "viewer1", "display_name": "只读小张", "role": "viewer", "password": "View0r@2026"},
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["must_change_password"] is True  # 新成员强制改密

    # 新成员登录：强制改密期间业务接口 403
    r = _login("viewer1", "View0r@2026")
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    vt = r.json()["token"]
    r = client.get("/api/v1/users", headers=_auth(vt))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "password_change_required"

    # 改密：弱密码拒绝，成功后解锁业务接口
    r = client.put(
        "/api/v1/auth/password", headers=_auth(vt),
        json={"old_password": "View0r@2026", "new_password": "12345678"},
    )
    assert r.status_code == 422
    r = client.put(
        "/api/v1/auth/password", headers=_auth(vt),
        json={"old_password": "wrong-old", "new_password": "NewPass@2026"},
    )
    assert r.status_code == 400  # 原密码错误
    r = client.put(
        "/api/v1/auth/password", headers=_auth(vt),
        json={"old_password": "View0r@2026", "new_password": "NewPass@2026"},
    )
    assert r.status_code == 200
    # 改密后旧 token 立即失效，必须重新登录
    assert client.get("/api/v1/users", headers=_auth(vt)).status_code == 401
    vt2 = _login("viewer1", "NewPass@2026").json()["token"]
    r = client.get("/api/v1/users", headers=_auth(vt2))
    assert r.status_code == 403 and r.json()["detail"] == "权限不足"  # viewer 无成员管理权


def test_disabled_user_token_invalid_immediately():
    token = _login("admin", "Admin@2026x").json()["token"]
    h = _auth(token)
    r = client.post(
        "/api/v1/users", headers=h,
        json={"username": "tempuser", "role": "operator", "password": "Temp0@2026x"},
    )
    uid = r.json()["id"]
    rt = _login("tempuser", "Temp0@2026x").json()["token"]

    # 停用后 token 立即失效
    r = client.patch(f"/api/v1/users/{uid}", headers=h, json={"status": "disabled"})
    assert r.status_code == 200
    r = client.get("/api/v1/auth/me", headers=_auth(rt))
    assert r.status_code == 401

    # 不能停用自己
    admin_id = client.get("/api/v1/auth/me", headers=h).json()["user"]["id"]
    r = client.patch(f"/api/v1/users/{admin_id}", headers=h, json={"status": "disabled"})
    assert r.status_code == 400


def test_last_admin_protection():
    token = _login("admin", "Admin@2026x").json()["token"]
    h = _auth(token)
    admin_id = client.get("/api/v1/auth/me", headers=h).json()["user"]["id"]
    # 当前只有一个 admin：降级被拒
    r = client.patch(f"/api/v1/users/{admin_id}", headers=h, json={"role": "operator"})
    assert r.status_code == 400 and "最后一个管理员" in r.json()["detail"]

    # 增加第二个 admin 后即可降级
    r = client.post(
        "/api/v1/users", headers=h,
        json={"username": "admin2", "role": "admin", "password": "Admin2@2026"},
    )
    assert r.status_code == 201
    admin2_id = r.json()["id"]
    r = client.patch(f"/api/v1/users/{admin2_id}", headers=h, json={"role": "operator"})
    assert r.status_code == 200


def test_password_change_flow_for_admin():
    r = _login("admin", "Admin@2026x")
    token = r.json()["token"]
    r = client.put(
        "/api/v1/auth/password", headers=_auth(token),
        json={"old_password": "Admin@2026x", "new_password": "Admin@2026x"},
    )
    # 新旧相同也是合法改密（强度通过即可）
    assert r.status_code == 200


def test_reset_password_forces_change():
    token = _login("admin", "Admin@2026x").json()["token"]
    h = _auth(token)
    me_id = client.get("/api/v1/auth/me", headers=h).json()["user"]["id"]
    # 重置密码成功，随后进入强制改密状态
    r = client.patch(f"/api/v1/users/{me_id}", headers=h, json={"password": "Re5et@2026x"})
    assert r.status_code == 200
    # 重置密码后旧 token 全部失效，用新密码登录才进入强制改密态
    assert client.get("/api/v1/users", headers=h).status_code == 401
    h2 = _auth(_login("admin", "Re5et@2026x").json()["token"])
    r = client.get("/api/v1/users", headers=h2)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "password_change_required"
    # 改密后恢复
    r = client.put(
        "/api/v1/auth/password", headers=h2,
        json={"old_password": "Re5et@2026x", "new_password": "Admin@2026x"},
    )
    assert r.status_code == 200
    h3 = _auth(_login("admin", "Admin@2026x").json()["token"])
    assert client.get("/api/v1/users", headers=h3).status_code == 200
