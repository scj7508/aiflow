"""验证三级抽取链路：模板命中、规则沉淀、LLM 冷启动与人工确认。"""
import os
import time

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)

import httpx
from pathlib import Path

from _auth import ensure_admin_token

BASE = "http://127.0.0.1:8017"
CLIENT_ID = 1
H = ensure_admin_token(1, "chain_admin", "Chain@2026pwd")
FX = Path(__file__).resolve().parent / "fixtures"
# LLM 冷启动在 CPU 上可能耗时较久，客户端超时需大于服务侧 LLM_TIMEOUT
CLIENT = httpx.Client(timeout=300)


def upload(name, label):
    # 文件名带时间戳：满足「同客户同文件名不重复」，脚本可重复执行
    unique = f"{Path(label).stem}_{int(time.time() * 1000)}{Path(label).suffix}"
    data = (FX / name).read_bytes() + b"\n" * (int(time.time() * 1000) % 97 + 1)
    r = CLIENT.post(
        BASE + "/api/v1/statements", params={"period": "2026-11", "client_id": CLIENT_ID}, headers=H,
        files={"file": (unique, data, "text/csv")},
    )
    return r


def transactions():
    r = CLIENT.get(BASE + "/api/v1/transactions", params={"period": "2026-11", "client_id": CLIENT_ID}, headers=H)
    return r.json()["items"]


def templates():
    return CLIENT.get(BASE + "/api/v1/rules/templates", headers=H).json()


def reviews():
    return CLIENT.get(BASE + "/api/v1/review-tasks", params={"client_id": CLIENT_ID}, headers=H).json()


def main():
    tpl_before = {t["id"]: t["hit_count"] for t in templates()}
    print("模板命中前:", tpl_before)

    # 1) 再传支付宝：应命中已有模板
    r = upload("alipay_sample.csv", "支付宝交易明细_202611.csv")
    print("模板命中上传:", r.status_code, r.json().get("row_count"), r.json().get("review_count"))
    tpl_after = {t["id"]: t["hit_count"] for t in templates()}
    print("模板命中后:", tpl_after)
    hits = [t for t in templates() if t["hit_count"] > tpl_before.get(t["id"], 0)]
    print("本轮命中模板:", [(t["id"], t["name"], t["hit_count"]) for t in hits])

    # 2) novel 表头：规则未命中 → 本地 LLM 冷启动
    r = upload("novel_bank_csv.csv", "陌生银行版式.csv")
    print("冷启动上传:", r.status_code, r.text[:200])

    items = transactions()
    novel = [x for x in items if x.get("summary") and "项目服务费" in x["summary"]]
    print("novel 解析样本:", [(x["summary"], x["amount"]) for x in novel[:3]])

    pending = [t for t in reviews() if t["issue_type"] == "template_pending"]
    print("待确认模板任务:", [(t["id"], t["status"]) for t in pending])
    # 只选 LLM 成功产出、带 header_map 的候选任务；降级任务需人工录入映射，跳过
    candidates = [t for t in pending if (t.get("payload") or {}).get("header_map")]
    print("可自动确认的候选:", [(t["id"], t["status"]) for t in candidates])

    if candidates:
        task_id = candidates[-1]["id"]
        detail = CLIENT.get(BASE + "/api/v1/review-tasks", params={"client_id": CLIENT_ID}, headers=H).json()
        target = next(t for t in detail if t["id"] == task_id)
        mapping = (target.get("payload") or {}).get("header_map")
        print("候选映射:", mapping)
        if mapping:
            confirm = CLIENT.post(
                BASE + f"/api/v1/review-tasks/{task_id}/resolve",
                params={"client_id": CLIENT_ID}, headers=H,
                json={"action": "confirm_template", "header_map": mapping},
            )
            print("确认模板:", confirm.status_code, confirm.text[:200])

    all_templates = templates()
    print("最终模板数:", len(all_templates))
    print("new templates:", [(t["id"], t["name"], t["origin"], t["confirmed"]) for t in all_templates[-3:]])


if __name__ == "__main__":
    main()
