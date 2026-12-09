"""单独探测本地 Ollama 冷启动映射，打印真实错误。"""
import os

for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(key, None)

from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.parsers.llm_extractor import LlmExtractor
from app.services.parsers.table_reader import find_header_row, read_table

fx = Path(__file__).resolve().parent / "fixtures" / "novel_bank_csv.csv"
rows = read_table(fx)
header_idx, headers = find_header_row(rows)
print("header_idx:", header_idx)
print("headers:", headers)
print("samples:", rows[header_idx + 1 : header_idx + 4])

try:
    mapping = LlmExtractor().propose_mapping(headers, rows[header_idx + 1 :])
    print("mapping:", mapping)
    from app.services.parsers.table_reader import extract_by_map
    result = extract_by_map(rows, header_idx, mapping)
    print("rows:", len(result))
    for r in result[:3]:
        print(" ", r.tx_date, r.amount, r.direction, r.summary, r.counterparty, r.balance)
except Exception as exc:
    import traceback
    traceback.print_exc()
