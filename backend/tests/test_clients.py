"""M2 客户域单测：客户 CRUD/校验/归档 + 账户台账，隔离内存库，不触碰真实数据。"""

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
from backend.app.routers import auth, bank_accounts, clients  # noqa: E402

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base.metadata.create_all(bind=engine)

seed_db = TestingSession()
tenant = Tenant(name="测试代账所")
seed_db.add(tenant)
seed_db.flush()
for username, role, pwd in [
    ("admin", "admin", "Admin@2026x"),
    ("op1", "operator", "Opera@2026x"),
    ("view1", "viewer", "View0r@2026x"),
]:
    seed_db.add(
        User(
            tenant_id=tenant.id,
            username=username,
            password_hash=security.hash_password(pwd),
            display_name=username,
            role=role,
        )
    )
seed_db.commit()
seed_db.close()


def override_get_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()


app = FastAPI()
app.include_router(auth.router, prefix="/api/v1")
app.include_router(clients.router, prefix="/api/v1")
app.include_router(bank_accounts.router, prefix="/api/v1")
app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)

B = "/api/v1"


def _login(username, password):
    r = client.post(f"{B}/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


ADMIN = _login("admin", "Admin@2026x")
OP = _login("op1", "Opera@2026x")
VIEW = _login("view1", "View0r@2026x")


def test_create_client_with_validation():
    good = {
        "name": "杭州星辰科技有限公司",
        "short_name": "星辰科技",
        "tax_no": "91330106MA2ABC123X",
        "legal_person": "张三",
        "industry": "商贸",
        "taxpayer_type": "small",
        "contact_name": "李会计",
        "contact_phone": "13800138000",
        "contact_email": "kj@star.com",
        "address": "杭州市西湖区",
        "remark": "",
    }
    r = client.post(f"{B}/clients", headers=OP, json=good)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["status"] == "active"
    assert data["statement_count"] == 0 and data["pending_review_count"] == 0

    # 重名 / 重税号 / 税号格式 / 电话格式 / 邮箱格式
    r = client.post(f"{B}/clients", headers=OP, json={"name": "杭州星辰科技有限公司"})
    assert r.status_code == 422 and "已存在" in r.json()["detail"]
    r = client.post(f"{B}/clients", headers=OP, json={"name": "另一家公司", "tax_no": good["tax_no"]})
    assert r.status_code == 422
    r = client.post(f"{B}/clients", headers=OP, json={"name": "另一家公司", "tax_no": "BADCODE"})
    assert r.status_code == 422
    r = client.post(f"{B}/clients", headers=OP, json={"name": "另一家公司", "contact_phone": "12345"})
    assert r.status_code == 422
    r = client.post(f"{B}/clients", headers=OP, json={"name": "另一家公司", "contact_email": "not-an-email"})
    assert r.status_code == 422
    # 空税号合法（个体户）
    r = client.post(f"{B}/clients", headers=OP, json={"name": "个体户老王"})
    assert r.status_code == 201


def test_list_filter_and_archive_flow():
    r = client.get(f"{B}/clients", headers=OP)
    assert r.status_code == 200
    total_active = r.json()["total"]
    assert total_active >= 2
    names = [c["name"] for c in r.json()["items"]]
    cid = next(c["id"] for c in r.json()["items"] if c["name"] == "杭州星辰科技有限公司")

    # viewer 可读不可写；operator 不可归档
    assert client.get(f"{B}/clients", headers=VIEW).status_code == 200
    assert client.post(f"{B}/clients", headers=VIEW, json={"name": "x"}).status_code == 403
    assert client.post(f"{B}/clients/{cid}/archive", headers=OP).status_code == 403

    # admin 归档 → 默认列表隐藏 → 归档筛选可见 → 恢复
    assert client.post(f"{B}/clients/{cid}/archive", headers=ADMIN).status_code == 200
    r = client.get(f"{B}/clients", headers=OP)
    assert all(c["id"] != cid for c in r.json()["items"])
    r = client.get(f"{B}/clients", headers=OP, params={"status": "archived"})
    assert any(c["id"] == cid for c in r.json()["items"])
    assert client.get(f"{B}/clients", headers=OP, params={"status": "all"}).json()["total"] == total_active

    # 归档后编辑被拒
    r = client.patch(f"{B}/clients/{cid}", headers=OP, json={"address": "新地址"})
    assert r.status_code == 400 and "仅可恢复" in r.json()["detail"]

    # 恢复后回到默认列表
    assert client.post(f"{B}/clients/{cid}/restore", headers=ADMIN).status_code == 200
    r = client.get(f"{B}/clients", headers=OP)
    assert any(c["id"] == cid for c in r.json()["items"])


def test_patch_client():
    r = client.post(f"{B}/clients", headers=OP, json={"name": "补丁公司"})
    cid = r.json()["id"]
    r = client.patch(f"{B}/clients/{cid}", headers=OP, json={"address": "新的地址", "industry": "服务业"})
    assert r.status_code == 200
    assert r.json()["address"] == "新的地址"
    # 名称改为已有名称被拒
    r = client.patch(f"{B}/clients/{cid}", headers=OP, json={"name": "杭州星辰科技有限公司"})
    assert r.status_code == 422
    # 无变更字段
    r = client.patch(f"{B}/clients/{cid}", headers=OP, json={})
    assert r.status_code == 400


def test_bank_accounts_crud():
    r = client.post(f"{B}/clients", headers=OP, json={"name": "账户测试公司"})
    cid = r.json()["id"]

    r = client.post(
        f"{B}/clients/{cid}/accounts", headers=OP,
        json={"kind": "bank", "bank_name": "工商银行杭州分行", "account_no": "1202***8899",
              "account_name": "账户测试公司", "opening_balance": "50000.00", "opening_date": "2026-11-01"},
    )
    assert r.status_code == 201, r.text
    acc = r.json()
    assert acc["opening_balance"] == "50000.00"

    # 非法类型 / 非法金额
    r = client.post(f"{B}/clients/{cid}/accounts", headers=OP, json={"kind": "paypal"})
    assert r.status_code == 422
    r = client.post(f"{B}/clients/{cid}/accounts", headers=OP, json={"kind": "alipay", "opening_balance": "abc"})
    assert r.status_code == 422

    # 列表 / 编辑期初余额 / 停用
    r = client.get(f"{B}/clients/{cid}/accounts", headers=VIEW)
    assert r.status_code == 200 and len(r.json()) == 1
    r = client.patch(
        f"{B}/clients/{cid}/accounts/{acc['id']}", headers=OP,
        json={"opening_balance": "60000.00", "status": "disabled"},
    )
    assert r.status_code == 200
    assert r.json()["opening_balance"] == "60000.00"
    assert r.json()["status"] == "disabled"

    # 不存在的客户 / 账户 → 404
    assert client.get(f"{B}/clients/99999/accounts", headers=OP).status_code == 404
    assert client.patch(f"{B}/clients/{cid}/accounts/99999", headers=OP, json={}).status_code == 404
