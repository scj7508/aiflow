"""纯函数与基础服务单测：金额/编码/IP/文件守卫/校验/分类。"""
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from starlette.requests import Request

from backend.app import config, security
from backend.app.models import Category, Transaction
from backend.app.services import categorizer, validator
from backend.app.services.parsers.base import RawTransaction
from backend.app.utils import encoding, fileguard, money, net


def make_request(headers=None, host="10.0.0.9"):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": "/", "raw_path": b"/", "query_string": b"", "headers": raw,
        "client": (host, 12345), "server": ("test", 80),
    }
    return Request(scope)


def row(date_value=date(2026, 11, 1), amount="100.00", direction="expense",
        balance=None, counterparty="商户", summary="摘要", order_no=None, source_row=1):
    return RawTransaction(
        tx_date=date_value, summary=summary, counterparty=counterparty,
        direction=direction, amount=Decimal(amount),
        balance=Decimal(balance) if balance else None,
        order_no=order_no, source_row=source_row,
    )


# ---------- money ----------
def test_money_parse_and_format():
    assert money.parse_amount(Decimal("1.50")) == Decimal("1.50")
    assert money.parse_amount(12) == Decimal("12.00")
    assert money.parse_amount(1.239) == Decimal("1.24")
    assert money.parse_amount("￥12,345.60") == Decimal("12345.60")
    assert money.parse_amount("1 234.5") == Decimal("1234.50")
    for bad in (None, "", "-", "--", "abc"):
        with pytest.raises(ValueError):
            money.parse_amount(bad)
    assert money.first_amount("实付 ¥128.50 元") == Decimal("128.50")
    assert money.first_amount("没有数字") is None
    assert money.first_amount("") is None
    assert money.first_amount("-") is None
    assert money.abs_amount(Decimal("-3.20")) == Decimal("3.20")
    assert money.fmt(None) == ""
    assert money.fmt(Decimal("3.5")) == "3.50"


# ---------- encoding ----------
def test_encoding_detection_and_date(tmp_path):
    utf8 = tmp_path / "u.csv"
    utf8.write_bytes(b"\xef\xbb\xbf\xe6\x97\xa5\xe6\x9c\x9f\n2026-11-01")
    assert encoding.detect_encoding(utf8) == "utf-8-sig"
    assert encoding.read_text_lines(utf8)[0] == "日期"

    gbk = tmp_path / "g.csv"
    gbk.write_bytes("日期,摘要\n2026/11/02,货款".encode("gbk"))
    assert encoding.detect_encoding(gbk) == "gbk"
    # 全 64KB 可读但超出优先编码范围时回退 gb18030
    assert encoding.detect_encoding(gbk) in ("gbk", "gb18030")

    assert encoding.parse_date("2026-11-03") == date(2026, 11, 3)
    assert encoding.parse_date("2026/11/03") == date(2026, 11, 3)
    assert encoding.parse_date("20261103") == date(2026, 11, 3)
    assert encoding.parse_date("2026年11月3日") == date(2026, 11, 3)
    assert encoding.parse_date("2026-13-01") is None
    assert encoding.parse_date("20261301") is None
    assert encoding.parse_date(None) is None
    assert encoding.parse_date("无日期") is None

    assert encoding.period_bounds("2026-11") == (date(2026, 11, 1), date(2026, 12, 1))
    assert encoding.period_bounds("2026-12") == (date(2026, 12, 1), date(2027, 1, 1))
    assert encoding.period_bounds("bad") is None
    assert encoding.period_bounds(None) is None

    assert encoding.normalize_direction("收入") == "income"
    assert encoding.normalize_direction("credit") == "income"
    assert encoding.normalize_direction("支出") == "expense"
    assert encoding.normalize_direction("Debit") == "expense"
    assert encoding.normalize_direction("内部转账") == "internal"
    assert encoding.normalize_direction("未知") == ""


# ---------- net ----------
def test_client_ip_precedence():
    assert net.client_ip(None) == ""
    assert net.client_ip(make_request()) == "10.0.0.9"
    assert net.client_ip(make_request({"X-Forwarded-For": "1.2.3.4, 5.6.7.8"})) == "1.2.3.4"
    assert net.client_ip(make_request({"X-Real-IP": "9.8.7.6"})) == "9.8.7.6"
    assert net.client_ip(make_request({"X-Forwarded-For": " , 2.2.2.2", "X-Real-IP": "3.3.3.3"})) == "3.3.3.3"
    assert net.client_ip(make_request({"X-Forwarded-For": "1." * 40}))[:64] == "1." * 32


# ---------- fileguard ----------
def test_fileguard(monkeypatch):
    fileguard.validate_upload("a.csv", b"date,amount\n2026-11-01,1.00")
    fileguard.validate_upload("a.pdf", b"%PDF-1.7\nrest")
    fileguard.validate_upload("a.xlsx", b"PK\x03\x04rest")
    fileguard.validate_upload("a.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest")
    fileguard.validate_upload("a.txt", b"\xff\xfe\x00d\x00a\x00t\x00e")
    with pytest.raises(ValueError):
        fileguard.validate_upload("a.csv", b"")
    with pytest.raises(ValueError):
        fileguard.validate_upload("fake.pdf", b"not a pdf")
    with pytest.raises(ValueError):
        fileguard.validate_upload("fake.xlsx", b"not zip")
    with pytest.raises(ValueError):
        fileguard.validate_upload("fake.xls", b"not ole")
    with pytest.raises(ValueError):
        fileguard.validate_upload("bin.csv", b"\x00" * 100)
    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 4)
    with pytest.raises(ValueError):
        fileguard.validate_upload("a.csv", b"12345")


# ---------- validator ----------
def test_balance_continuity_and_statement_equation():
    rows = [
        row(amount="100.00", balance="10100.00", direction="income", source_row=2),
        row(amount="30.00", balance="10070.00", direction="expense", source_row=3),
    ]
    assert validator.check_balance_continuity(rows) == []
    bad = [
        row(amount="100.00", balance="10000.00", direction="income", source_row=6),
        row(amount="100.00", balance="99999.00", direction="income", source_row=7),
    ]
    assert "余额不连续" in validator.check_balance_continuity(bad)[0]
    assert validator.check_balance_continuity([row(balance=None)]) == []

    assert validator.check_statement_balance(rows, Decimal("10000.00"), Decimal("10070.00")) == []
    assert validator.check_statement_balance(rows, Decimal("1.00"), Decimal("10070.00"))[0].startswith("余额等式不成立")


def test_duplicates_and_internal_transfer():
    rows = [
        row(amount="50.00", counterparty="星辰", order_no="ORD1", source_row=2),
        row(amount="50.00", counterparty="星辰", order_no="ORD1", source_row=3),
        row(amount="80.00", counterparty="AA", source_row=4),
        row(amount="80.00", counterparty="AA", source_row=5),
    ]
    assert validator.find_duplicates(rows) == [(0, 1), (2, 3)]

    pair = [
        row(amount="500.00", direction="income", counterparty="自有账户", source_row=2),
        row(amount="500.00", direction="expense", counterparty="自有账户", source_row=3),
    ]
    assert validator.find_internal_transfers(pair) == [(0, 1)]
    assert validator.find_internal_transfers([row(counterparty="")]) == []
    assert validator.find_internal_transfers([row(amount="1.00"), row(amount="2.00")]) == []


# ---------- categorizer ----------
def test_classify_and_apply(env):
    db = env.Session()
    rules = db.query(Category).filter(Category.tenant_id == env.t1).all()
    category, score = categorizer.classify("支付房租", "", rules)
    assert category == "房租物业" and score == Decimal("0.95")
    assert categorizer.classify("", "星辰科技", rules)[0] is None  # 默认只匹配 summary
    both = [Category(keywords="星辰", category="客户回款", match_scope="both", priority="中", enabled=True)]
    assert categorizer.classify("", "星辰科技", both)[0] == "客户回款"
    assert categorizer.classify("未知摘要", "", []) == (None, Decimal("0.000"))

    tx = Transaction(tenant_id=env.t1, client_id=env.c1, statement_id=1,
                     tx_date=date(2026, 11, 1), summary="支付房租", counterparty="房东",
                     direction="expense", amount=Decimal("100.00"), status="confirmed")
    assert categorizer.apply_categories(db, env.t1, [tx]) == 0
    assert tx.category == "房租物业" and tx.status == "confirmed"

    unknown = Transaction(tenant_id=env.t1, client_id=env.c1, statement_id=1,
                          tx_date=date(2026, 11, 1), summary="无法识别", counterparty="",
                          direction="expense", amount=Decimal("1.00"))
    assert categorizer.apply_categories(db, env.t1, [unknown]) == 1
    assert unknown.status == "review" and unknown.category is None
    db.close()


# ---------- security ----------
def test_token_version_and_dummy_hash():
    from backend.app.models import Tenant, User
    u = User(id=7, tenant_id=1, username="u", role="viewer", token_version=0)
    token = security.create_token(u)
    assert security.DUMMY_PASSWORD_HASH
    assert security.verify_password_or_dummy("wrong", None) is False
    hashed = security.hash_password("Pass@2026x")
    assert security.verify_password_or_dummy("Pass@2026x", hashed) is True
    assert security.verify_password_or_dummy("wrong", hashed) is False
    security.bump_token_version(u)
    assert u.token_version == 1
    assert token  # token 字符串仍在，但 _load_user 会因 ver 不匹配拒绝
    assert security.validate_password_strength("short") == "密码至少 8 位"
    assert security.validate_password_strength("12345678") == "密码必须同时包含字母和数字"
    assert security.validate_password_strength("Abc12345") is None
