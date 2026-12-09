"""全路由集成测试：上传去重/异步、台账过滤、报表聚合、复核、审计、规则。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

B = "/api/v1"
CSV = (
    "支付宝交易明细\n"
    "交易时间,交易分类,交易对方,商品说明,收/支,金额,交易状态,余额,交易号\n"
    "2026-11-01,房租,房东,支付房租,支出,30.00,成功,4970.00,ORD1\n"
    "2026-12-03,服务费,星辰科技,项目服务费,收入,100.00,成功,5070.00,ORD2\n"
    "2026-12-04,餐饮,餐厅,午餐,支出,20.00,成功,5050.00,ORD3\n"
)


def upload(env, headers, name="账单.csv", content=CSV, client_id=None, account_id=None):
    params = {"client_id": client_id or env.c1}
    if account_id:
        params["account_id"] = account_id
    return env.client.post(
        f"{B}/statements", headers=headers, params=params,
        files={"file": (name, content.encode("utf-8"), "text/csv")},
    )


def test_upload_async_and_statement_lifecycle(env):
    admin = env.login(env.t1, "admin")
    op = env.login(env.t1, "operator")
    viewer = env.login(env.t1, "viewer")

    assert viewer and op
    assert upload(env, viewer).status_code == 403
    assert upload(env, op, client_id=env.c2).status_code == 404
    assert env.client.post(f"{B}/statements", headers=op, files={"file": ("a.csv", b"x")}).status_code == 422

    r = upload(env, op)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    # 响应体在后台任务前序列化；任务完成后查 progress 才是最终状态
    progress = env.client.get(f"{B}/statements/{sid}/progress", headers=op,
                              params={"client_id": env.c1}).json()
    assert progress["status"] == "done" and progress["row_count"] == 3

    # 同名拒绝；改名同内容也被 hash 兜底拒绝
    assert upload(env, op).status_code == 409
    assert upload(env, op, name="换个名字.csv").status_code == 409
    # 不同客户互不影响
    assert upload(env, env.login(env.t2, "admin"), client_id=env.c2).status_code == 200

    # 进度 / 列表 / 分页
    assert env.client.get(f"{B}/statements/{sid}/progress", headers=op,
                          params={"client_id": env.c1}).json()["status"] == "done"
    assert env.client.get(f"{B}/statements/{sid}/progress", headers=op,
                          params={"client_id": env.c2}).status_code == 404
    assert len(env.client.get(f"{B}/statements", headers=op, params={"client_id": env.c1}).json()) == 1
    assert len(env.client.get(f"{B}/statements", headers=op,
                              params={"client_id": env.c1, "page": 9, "size": 999}).json()) == 0

    # 文件守卫
    assert upload(env, op, name="fake.pdf", content="not pdf").status_code == 400
    assert upload(env, op, name="bin.csv", content="\x00" * 100).status_code == 400

    # 归档客户不能上传
    admin_login = admin
    assert env.client.post(f"{B}/clients/{env.c1}/archive", headers=admin_login).status_code == 200
    r = upload(env, op)
    assert r.status_code == 400 and "归档" in r.json()["detail"]
    assert env.client.post(f"{B}/clients/{env.c1}/restore", headers=admin_login).status_code == 200

    # 删除：operator 无权，admin 可删，删除后同名可再传
    assert env.client.delete(f"{B}/statements/{sid}", headers=op,
                             params={"client_id": env.c1}).status_code == 403
    assert env.client.delete(f"{B}/statements/{sid}", headers=admin,
                             params={"client_id": env.c1}).status_code == 200
    assert env.client.delete(f"{B}/statements/{sid}", headers=admin,
                             params={"client_id": env.c1}).status_code == 404
    assert upload(env, op).status_code == 200


def test_ledger_date_filters_and_report(env):
    op = env.login(env.t1, "operator")
    r = upload(env, op)
    assert r.status_code == 200

    # 按交易日期过滤，一个文件跨两个月
    params = {"client_id": env.c1}
    all_rows = env.client.get(f"{B}/transactions", headers=op, params=params).json()
    assert all_rows["total"] == 3
    assert all_rows["items"][0]["tx_date"] == "2026-12-04"

    nov = env.client.get(f"{B}/transactions", headers=op,
                         params={**params, "start_date": "2026-11-01", "end_date": "2026-11-30"}).json()
    assert nov["total"] == 1 and nov["items"][0]["summary"] == "支付房租"
    dec = env.client.get(f"{B}/transactions", headers=op, params={**params, "period": "2026-12"}).json()
    assert dec["total"] == 2
    assert env.client.get(f"{B}/transactions", headers=op, params={**params, "period": "bad"}).json()["total"] == 3
    assert env.client.get(f"{B}/transactions", headers=op,
                          params={**params, "direction": "income", "keyword": "服务"}).json()["total"] == 1
    assert env.client.get(f"{B}/transactions", headers=op,
                          params={**params, "size": -5, "page": -2}).status_code == 200
    assert env.client.get(f"{B}/transactions/99999", headers=op, params=params).status_code == 404
    assert env.client.get(f"{B}/transactions/{all_rows['items'][0]['id']}", headers=op, params=params).status_code == 200
    assert env.client.get(f"{B}/transactions", headers=op, params={"client_id": env.c2}).status_code == 404

    # 报表：SQL 聚合结果与逐笔台账一致
    summary = env.client.get(f"{B}/reports/summary", headers=op, params=params).json()
    assert summary["income"] == "100.00" and summary["expense"] == "30.00"  # 午餐低置信未确认，不计入
    assert summary["net"] == "70.00" and summary["date_range"] == "全部日期"
    assert {c["category"]: c["amount"] for c in summary["by_category"]} == {"房租物业": "30.00"}
    nov_report = env.client.get(f"{B}/reports/summary", headers=op,
                                params={**params, "start_date": "2026-11-01"}).json()
    assert nov_report["expense"] == "30.00" and "2026-11-01" in nov_report["date_range"]


def test_review_resolve_and_tenant_depth(env):
    op = env.login(env.t1, "operator")
    admin = env.login(env.t1, "admin")
    r = upload(env, op, content=CSV.replace("支出,30.00", "支出,abc"))
    assert r.status_code == 200
    tasks = env.client.get(f"{B}/review-tasks", headers=op,
                           params={"client_id": env.c1}).json()
    assert isinstance(tasks, list)
    assert env.client.get(f"{B}/review-tasks", headers=op,
                          params={"client_id": env.c2}).status_code == 404

    if tasks:
        tid = tasks[0]["id"]
        # 跨租户处理必须 404
        other = env.login(env.t2, "admin")
        assert env.client.post(f"{B}/review-tasks/{tid}/resolve", headers=other,
                               params={"client_id": env.c2}, json={"action": "ignore"}).status_code == 404
        assert env.client.post(f"{B}/review-tasks/{tid}/resolve", headers=op,
                               params={"client_id": env.c1},
                               json={"action": "edit_category", "category": "房租物业",
                                     "amount": "30", "note": "人工订正"}).status_code == 200

    # 模板确认/拒绝分支
    sid = upload(env, op, name="模板.csv").json()["id"]
    db = env.Session()
    from backend.app.models import ReviewTask
    db.add(ReviewTask(
        tenant_id=env.t1, client_id=env.c1, statement_id=sid,
        issue_type="template_pending", detail="待确认",
        payload={"headers": ["交易日期", "摘要", "交易金额"],
                 "header_map": {"date": 0, "amount": 2, "summary": 1},
                 "fingerprint": "test-fp", "source_type": "alipay_csv"},
        status="pending",
    ))
    db.commit()
    task_id = (db.query(ReviewTask)
               .filter(ReviewTask.issue_type == "template_pending")
               .order_by(ReviewTask.id.desc()).first().id)
    db.close()
    bad = env.client.post(f"{B}/review-tasks/{task_id}/resolve", headers=op,
                          params={"client_id": env.c1},
                          json={"action": "confirm_template", "header_map": {"date": 0}})
    assert bad.status_code == 400
    ok = env.client.post(f"{B}/review-tasks/{task_id}/resolve", headers=admin,
                         params={"client_id": env.c1}, json={"action": "confirm_template"})
    assert ok.status_code == 200
    from backend.app.models import Template
    db = env.Session()
    assert db.query(Template).filter(Template.tenant_id == env.t1, Template.source_type == "alipay_csv").count() >= 1
    db.close()


def test_audit_rules_and_health(env, monkeypatch):
    op = env.login(env.t1, "operator")
    admin = env.login(env.t1, "admin")
    viewer = env.login(env.t1, "viewer")
    upload(env, op)

    assert env.client.get(f"{B}/audit-logs", headers=viewer).status_code == 403
    logs = env.client.get(f"{B}/audit-logs", headers=admin, params={"limit": 200}).json()
    assert logs["total"] >= 2 and logs["items"]
    assert "+08:00" in logs["items"][0]["created_at"]
    actions = {i["action"] for i in logs["items"]}
    assert {"upload_statement", "parse_statement"} <= actions
    env.client.get(f"{B}/audit-logs", headers=admin,
                   params={"action": "upload_statement", "user_id": 1, "client_id": env.c1, "limit": 1, "offset": 0})

    assert env.client.get(f"{B}/rules/categories", headers=viewer).status_code == 200
    created = env.client.post(f"{B}/rules/categories", headers=op,
                              json={"keywords": "星巴克", "category": "办公费", "priority": "中", "match_scope": "both"})
    assert created.status_code == 200
    assert env.client.get(f"{B}/rules/templates", headers=viewer).status_code == 200
    assert env.client.patch(f"{B}/rules/templates/99999", headers=op,
                            json={"enabled": False}).status_code == 404
    llm = env.client.get(f"{B}/rules/llm-status", headers=viewer).json()
    assert llm["deployment"] == "local_ollama" and llm["external_access"] is False

    from fastapi.testclient import TestClient
    from backend.app import main
    main_client = TestClient(main.app)
    monkeypatch.setattr(main, "check_db", lambda: True)
    assert main_client.get("/health").json()["database"] == "ok"
    monkeypatch.setattr(main, "check_db", lambda: False)
    assert main_client.get("/health").status_code == 503
