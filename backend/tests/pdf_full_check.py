"""完整 PDF 验证：文本型 + 扫描件，含页码溯源与模板沉淀（token 鉴权版）。"""
import os
for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
import httpx
from pathlib import Path

from _auth import ensure_admin_token

BASE = "http://127.0.0.1:8017"
CLIENT_ID = 1
H = ensure_admin_token(1, "pdf_admin", "Pdf@2026x")
FX = Path(__file__).resolve().parent / "fixtures"

client = httpx.Client(timeout=300)
for name, label in [("bank_text.pdf", "银行流水_文本型.pdf"), ("bank_scanned.pdf", "银行流水_扫描件.pdf")]:
    # 内容尾部追加换行：file_hash 变化，绕开重复上传 409
    data = (FX / name).read_bytes() + b"\n"
    r = client.post(BASE + "/api/v1/statements", params={"period": "2026-11", "client_id": CLIENT_ID}, headers=H,
                    files={"file": (label, data, "application/pdf")})
    if r.status_code != 200:
        print(f"upload {label}: FAILED", r.status_code, r.text[:400])
        continue
    sid = r.json().get("id")
    print(f"upload {label}:", r.status_code, r.json().get("row_count"), "reviews:", r.json().get("review_count"))
    items = client.get(BASE + "/api/v1/transactions", params={"period": "2026-11", "size": 200, "client_id": CLIENT_ID}, headers=H).json()["items"]
    rows = [x for x in items if x.get("statement_id") == sid]
    print("  rows:", [(x["summary"], x["amount"], "p" + str(x.get("source_page"))) for x in rows[:5]])

tpls = client.get(BASE + "/api/v1/rules/templates", headers=H).json()
print("pdf templates:", [(t["id"], t["origin"], t["confirmed"], t["hit_count"]) for t in tpls if t["source_type"] == "bank_pdf"])
