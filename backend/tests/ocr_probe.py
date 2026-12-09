"""验证扫描件 OCR：优先 PaddleOCR，失败降级 tesseract。"""
import sys
sys.path.insert(0, "backend")
from pathlib import Path
from app.services.parsers.pdf_reader import read_pdf_tables, has_text_layer, OCR_ENGINE
fx = Path("backend/tests/fixtures/bank_scanned.pdf")
print("text_layer:", has_text_layer(fx))
rows, page_map = read_pdf_tables(fx)
print("ocr_engine:", OCR_ENGINE)
print("rows:", len(rows))
for r in rows[:8]:
    print(" ", r)
