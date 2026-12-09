"""入库事务边界单测：失败回滚、跨月账期、内部划转、期初等式。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from backend.app.models import ReviewTask, Statement, Transaction
from backend.app.services import ingest

B = "/api/v1"
HEADER = "交易时间,交易分类,交易对方,商品说明,收/支,金额,交易状态,余额,交易号\n"


def test_failed_parse_rolls_back_transactions(env, monkeypatch):
    db = env.Session()
    stmt = Statement(
        tenant_id=env.t1, client_id=env.c1, source_type="alipay_csv",
        original_name="broken.csv", stored_path="/not/exist.csv", status="pending",
    )
    db.add(stmt)
    db.commit()
    db.refresh(stmt)

    def boom(*args, **kwargs):
        raise RuntimeError("extractor exploded")

    monkeypatch.setattr(ingest, "extract_with_chain", boom)
    with pytest.raises(RuntimeError):
        ingest.process_statement(db, stmt)
    assert stmt.status == "failed" and "exploded" in stmt.error_message
    assert db.query(Transaction).filter(Transaction.statement_id == stmt.id).count() == 0
    assert db.query(ReviewTask).filter(ReviewTask.statement_id == stmt.id).count() == 0
    db.close()


def test_period_backfill_internal_transfer_and_balance_issue(env):
    op = env.login(env.t1, "operator")
    content = HEADER + (
        "2026-11-01,转账,自有账户,内部划出,支出,100.00,成功,49900.00,T1\n"
        "2026-11-01,转账,自有账户,内部划入,收入,100.00,成功,50000.00,T2\n"
        "2026-12-03,服务费,星辰科技,项目服务费,收入,50.00,成功,50100.00,T3\n"
    )
    r = env.client.post(
        f"{B}/statements", headers=op,
        params={"client_id": env.c1, "account_id": env.acc},
        files={"file": ("跨月内部划转.csv", content.encode("utf-8"), "text/csv")},
    )
    assert r.status_code == 200, r.text
    db = env.Session()
    stmt = db.get(Statement, r.json()["id"])
    assert stmt.status == "done" and " ~ " in stmt.period
    types = {t.issue_type for t in db.query(ReviewTask).filter(ReviewTask.statement_id == stmt.id).all()}
    assert "internal_transfer" in types
    assert "balance_mismatch" in types  # 期初 50000 与首行余额变动不符
    assert db.query(Transaction).filter(Transaction.statement_id == stmt.id).count() == 3
    db.close()
