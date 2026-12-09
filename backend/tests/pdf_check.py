"""验证 PDF 解析：文本型上传、台账结果、页码溯源、模板沉淀。"""
import os
for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)
import httpx
from pathlib import Path
BASE = "http://127.0.0.1:8017"
H = {"X-Tenant-Id": "1", "X-Client-Id": "1"}
FX = Path(__file__).resolve().parent / "fixtures"

r = httpx.post(BASE + "/api/v1/statements", params={"period": "2026-11"}, headers=H,
               files={"file": ("银行流水_202611.pdf", (FX / "bank_text.pdf").read_bytes(), "application/pdf")})
print("upload text pdf:", r.status_code, r.text[:200])

sid = r.json()["id"]
items = httpx.get(BASE + "/api/v1/transactions", params={"period": "2026-11"}, headers=H).json()["items"]
pdf_rows = [x for x in items if x.get("statement_id") == sid]
print("pdf rows (latest statement):", [(x["summary"], x["amount"], x.get("source_page")) for x in pdf_rows[:6]])

tpls = httpx.get(BASE + "/api/v1/rules/templates", headers=H).json()
pdf_tpls = [t for t in tpls if t["source_type"] == "bank_pdf"]
print("pdf templates:", [(t["id"], t["origin"], t["confirmed"]) for t in pdf_tpls])
