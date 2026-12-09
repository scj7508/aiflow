"""端到端验证：健康、上传、台账、报表、复核、模板、LLM 状态（token 鉴权版）。"""
import os
import time

os.environ.pop("HTTP_PROXY", None)
os.environ.pop("HTTPS_PROXY", None)
os.environ.pop("ALL_PROXY", None)
os.environ.pop("http_proxy", None)
os.environ.pop("https_proxy", None)
os.environ.pop("all_proxy", None)

import httpx
from pathlib import Path

from _auth import ensure_admin_token

BASE = "http://127.0.0.1:8017"
CLIENT_ID = 1
# 专用验证账号（tenant 1 内 admin），不依赖种子账号的强制改密状态
H = ensure_admin_token(1, "e2e_admin", "E2e@2026pwd")
FX = Path(__file__).resolve().parent / "fixtures"


def show(label, resp, limit=220):
    print(f"{label}: {resp.status_code} {resp.text[:limit]}")


def main():
    show("health", httpx.get(BASE + "/health"))
    print("-" * 60)

    cases = [
        ("alipay_sample.csv", "支付宝交易明细_202611.csv"),
        ("wechat_sample.csv", "微信支付账单_202611.csv"),
    ]
    for name, label in cases:
        unique = f"{Path(label).stem}_{int(time.time() * 1000)}{Path(label).suffix}"
        r = httpx.post(
            BASE + "/api/v1/statements", params={"period": "2026-11", "client_id": CLIENT_ID}, headers=H,
            files={"file": (unique, (FX / name).read_bytes() + b"\n" * (int(time.time() * 1000) % 97 + 1), "text/csv")},
        )
        show("upload " + unique, r)

    for path, params in [
        ("/api/v1/statements", {"client_id": CLIENT_ID}),
        ("/api/v1/transactions", {"period": "2026-11", "client_id": CLIENT_ID}),
        ("/api/v1/reports/summary", {"period": "2026-11", "client_id": CLIENT_ID}),
        ("/api/v1/review-tasks", {"client_id": CLIENT_ID}),
        ("/api/v1/rules/templates", {}),
        ("/api/v1/rules/llm-status", {}),
    ]:
        show(path, httpx.get(BASE + path, params=params, headers=H))
        print()


if __name__ == "__main__":
    main()
