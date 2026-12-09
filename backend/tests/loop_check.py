"""隔离验证「模板回流闭环」：LLM 冷启动 → 人工确认 → 同类版式命中模板。

自包含、可重复执行：使用独立租户 99，运行前清空该租户全部业务数据，
不依赖任何历史模板或复核任务，避免多脚本共用一个数据库造成的误判。

覆盖链路：
    ① 陌生表头账单 → 规则不命中 → 本地 LLM 冷启动产出列映射(extractor=llm)
       → 生成 template_pending 候选任务
    ② 人工确认候选 → 沉淀为 confirmed 的 manual 模板
    ③ 同类版式再上传 → 指纹命中模板(extractor=template) → hit_count +1
       → 不再调用 LLM、不再产生新的候选任务

运行（api 容器内）：python backend/tests/loop_check.py
"""
import os
import sys
from pathlib import Path

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)

import httpx
from sqlalchemy import text

sys.path.insert(0, "/app")
from backend.app.database import engine  # noqa: E402
from _auth import ensure_admin_token  # noqa: E402

BASE = "http://127.0.0.1:8017"
TENANT_ID = 99
CLIENT_ID = 99
H = {"X-Tenant-Id": str(TENANT_ID), "X-Client-Id": str(CLIENT_ID)}  # 在 main() 中替换为 token 头
FX = Path(__file__).resolve().parent / "fixtures"
PERIOD = "2026-11"

# CPU 上的本地 LLM 冷启动可能耗时较久，客户端超时需大于服务侧 LLM_TIMEOUT
CLIENT = httpx.Client(timeout=300)
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" | {detail}" if detail else ""))


def setup_isolated_tenant() -> None:
    """创建独立租户/客户并清空其历史数据，保证验证不受其他测试污染。"""
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO tenants (id, name, status) VALUES (:id, :name, 'active') ON CONFLICT DO NOTHING"),
            {"id": TENANT_ID, "name": "闭环验证隔离机构"},
        )
        conn.execute(
            text(
                "INSERT INTO clients (id, tenant_id, name, status) VALUES (:id, :t, :name, 'active')"
                " ON CONFLICT DO NOTHING"
            ),
            {"id": CLIENT_ID, "t": TENANT_ID, "name": "闭环验证客户"},
        )
        # 子表先删，避免外键顺序问题
        for table in (
            "review_tasks", "transactions", "statements",
            "templates", "audit_logs", "categories",
        ):
            conn.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": TENANT_ID})


def upload(label: str, variant: bool = False) -> dict:
    # variant=True 时内容尾部追加换行：file_hash 变化（绕开重复上传 409），
    # 但表头指纹不变，仍验证「同类版式命中模板」
    data = (FX / "novel_bank_csv.csv").read_bytes()
    if variant:
        data += b"\n"
    r = CLIENT.post(
        BASE + "/api/v1/statements", params={"period": PERIOD, "client_id": CLIENT_ID}, headers=H,
        files={"file": (label, data, "text/csv")},
    )
    if r.status_code != 200:
        print(f"   上传失败: HTTP {r.status_code} {r.text[:300]}")
        return {}
    return r.json()


def transactions(statement_id: int) -> list[dict]:
    r = CLIENT.get(
        BASE + "/api/v1/transactions",
        params={"period": PERIOD, "size": 200, "client_id": CLIENT_ID}, headers=H,
    )
    r.raise_for_status()
    return [x for x in r.json()["items"] if x.get("statement_id") == statement_id]


def templates() -> list[dict]:
    r = CLIENT.get(BASE + "/api/v1/rules/templates", headers=H)
    r.raise_for_status()
    return r.json()


def pending_template_tasks() -> list[dict]:
    r = CLIENT.get(BASE + "/api/v1/review-tasks", params={"status": "pending", "client_id": CLIENT_ID}, headers=H)
    r.raise_for_status()
    return [t for t in r.json() if t["issue_type"] == "template_pending"]


def finish() -> int:
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    total = len(CHECKS)
    print(f"\n===== 模板回流闭环: {passed}/{total} PASS =====")
    if passed != total:
        for name, ok, detail in CHECKS:
            if not ok:
                print(f"  FAILED: {name} | {detail}")
        return 1
    print("结论: 本地 LLM 冷启动产出的列映射经人工确认后沉淀为模板，")
    print("      同类版式账单再次上传直接命中模板，不再调用大模型。")
    return 0


def main() -> int:
    global H
    setup_isolated_tenant()
    H = ensure_admin_token(TENANT_ID, "loop_admin", "Loop@2026x")
    print("隔离租户:", TENANT_ID, "| 台账与客户数据已清空 | token 鉴权就绪\n")

    # ---- ① 陌生表头：规则不命中，触发本地 LLM 冷启动 ----
    print("① 首次上传陌生版式账单")
    first = upload("陌生银行版式_首次.csv")
    if not first:
        check("首次上传解析成功", False, "接口返回非 200")
        return finish()
    rows1 = transactions(first["id"])
    check("首次上传解析出 4 条交易", first["row_count"] == 4 and len(rows1) == 4,
          f"row_count={first['row_count']}, 台账={len(rows1)}")
    check("首次走 LLM 冷启动", bool(rows1) and all(x.get("extractor") == "llm" for x in rows1),
          f"extractor={sorted({x.get('extractor') for x in rows1})}")

    candidates = [t for t in pending_template_tasks()
                  if (t.get("payload") or {}).get("header_map")]
    check("生成可确认的候选模板任务", len(candidates) == 1, f"候选数={len(candidates)}")
    if not candidates:
        return finish()

    task = candidates[-1]
    mapping = task["payload"]["header_map"]
    print("   候选映射:", mapping)

    # ---- ② 人工确认，沉淀为正式模板 ----
    print("\n② 人工确认候选模板")
    r = CLIENT.post(
        BASE + f"/api/v1/review-tasks/{task['id']}/resolve",
        params={"client_id": CLIENT_ID}, headers=H,
        json={"action": "confirm_template", "header_map": mapping},
    )
    check("确认接口返回成功", r.status_code == 200, f"HTTP {r.status_code} {r.text[:120]}")
    if r.status_code != 200:
        return finish()
    tpl_id = r.json().get("template_id")
    check("确认后回填 template_id", bool(tpl_id), f"template_id={tpl_id}")

    tpl = next((t for t in templates() if t["id"] == tpl_id), None)
    check("沉淀为已确认 manual 模板",
          tpl is not None and tpl["origin"] == "manual" and tpl["confirmed"] is True,
          f"origin={tpl and tpl['origin']}, confirmed={tpl and tpl['confirmed']}")
    hit_before = tpl["hit_count"] if tpl else -1
    print("   模板命中次数(确认后):", hit_before)

    # ---- ③ 同类版式再上传：应直接命中模板，不再走 LLM ----
    print("\n③ 再上传同类版式账单")
    second = upload("陌生银行版式_第二份.csv", variant=True)
    if not second:
        check("二次上传解析成功", False, "接口返回非 200")
        return finish()
    rows2 = transactions(second["id"])
    check("二次上传解析出 4 条交易", second["row_count"] == 4 and len(rows2) == 4,
          f"row_count={second['row_count']}, 台账={len(rows2)}")
    check("二次上传命中模板(extractor=template)",
          bool(rows2) and all(x.get("extractor") == "template" for x in rows2),
          f"extractor={sorted({x.get('extractor') for x in rows2})}")
    check("交易绑定已确认模板",
          bool(rows2) and all(x.get("template_id") == tpl_id for x in rows2),
          f"template_id={sorted({x.get('template_id') for x in rows2})}")

    tpl2 = next((t for t in templates() if t["id"] == tpl_id), None)
    hit_after = tpl2["hit_count"] if tpl2 else -1
    check("模板命中次数 +1", hit_after == hit_before + 1, f"{hit_before} → {hit_after}")

    new_pending = [t for t in pending_template_tasks() if t["id"] != task["id"]]
    check("不再产生新的候选模板任务", len(new_pending) == 0, f"新增待确认={len(new_pending)}")

    return finish()


if __name__ == "__main__":
    sys.exit(main())
