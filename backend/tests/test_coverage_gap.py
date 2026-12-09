"""补充测试：PDF 底层工具、模板治理、LLM 降级、失败进度等边界分支。"""
import io
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from backend.app import config
from backend.app.models import Statement, Template
from backend.app.services.parsers import pdf_reader, registry
from backend.app.services.parsers import table_reader

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_pdf_pure_helpers():
    assert pdf_reader._rows_from_cells([[None, " a ", ""], ["", None, ""]]) == [["", "a", ""]]
    lines = [
        {"x": 1, "y": 10.0, "text": "日期"},
        {"x": 5, "y": 11.0, "text": "金额"},
        {"x": 2, "y": 30.0, "text": "2026-11-01"},
    ]
    groups = pdf_reader._group_lines_into_rows(lines)
    assert len(groups) == 2
    assert [g["text"] for g in groups[0]] == ["日期", "金额"]
    assert pdf_reader.has_text_layer(FIXTURES / "not_exist.pdf") is False


def test_ocr_tesseract_mock(monkeypatch):
    class Proc:
        returncode = 0
        stdout = b"2026-11-01  \xe8\xb4\xb7\xe6\xac\xbe  1.00\n\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Proc())
    img = Image.new("RGB", (8, 8), "white")
    rows = pdf_reader._ocr_tesseract_rows(img)
    assert len(rows) == 1 and rows[0][0] == "2026-11-01"

    class Failed:
        returncode = 1
        stdout = b""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Failed())
    assert pdf_reader._ocr_tesseract_rows(img) == []


def test_pdf_table_routes(monkeypatch):
    pdf = FIXTURES / "bank_text.pdf"
    if pdf.exists():
        rows, pages = pdf_reader.read_text_tables(pdf)
        assert all(isinstance(p, int) for p in pages.values())

    monkeypatch.setattr(pdf_reader, "has_text_layer", lambda p: False)
    monkeypatch.setattr(pdf_reader, "OCR_ENGINE", "paddleocr")
    monkeypatch.setattr(pdf_reader, "read_scanned_tables",
                        lambda p: ([["a", "b"]], {0: 1}))
    assert pdf_reader.read_pdf_tables(pdf) == ([["a", "b"]], {0: 1})

    def broken(p):
        raise RuntimeError("paddle missing")

    monkeypatch.setattr(pdf_reader, "read_scanned_tables", broken)
    monkeypatch.setattr(pdf_reader, "read_scanned_tables_tesseract",
                        lambda p: ([["x"]], {0: 2}))
    assert pdf_reader.read_pdf_tables(pdf) == ([["x"]], {0: 2})


def test_template_crud_via_rules(env):
    op = env.login(env.t1, "operator")
    db = env.Session()
    tpl = Template(
        tenant_id=env.t1, name="手工模板", source_type="alipay_csv", format="csv",
        fingerprint="fp-gap", header_map={"date": 0, "amount": 1},
        sample_headers=["交易日期", "金额"], confirmed=False, enabled=True,
    )
    db.add(tpl)
    db.commit()
    tid = tpl.id
    db.close()
    r = env.client.patch(
        f"/api/v1/rules/templates/{tid}", headers=op,
        json={"header_map": {"date": 0, "amount": 2}, "enabled": False, "confirmed": True},
    )
    assert r.status_code == 200 and r.json()["confirmed"] is True
    assert r.json()["header_map"]["amount"] == 2


def test_llm_degradation_and_template_fallback(env, tmp_path, monkeypatch):
    xlsx = tmp_path / "a.xlsx"
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["交易日期", "金额"])
    wb.active.append(["2026-11-01", "1.00"])
    wb.save(xlsx)

    def broken_extractor(*args, **kwargs):
        raise ValueError("规则不可用")

    class BrokenLLM:
        def propose_mapping(self, *args, **kwargs):
            raise RuntimeError("模型不可用")

    monkeypatch.setattr(registry, "get_extractor", broken_extractor)
    monkeypatch.setattr(registry, "LlmExtractor", BrokenLLM)
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    out = registry.extract_with_chain(xlsx, "bank_excel")
    assert out.rows == [] and out.extractor == "llm"

    monkeypatch.setattr(config, "LLM_ENABLED", False)
    assert registry.extract_with_chain(xlsx, "bank_excel").rows == []


def test_failed_progress_stages(env):
    op = env.login(env.t1, "operator")
    db = env.Session()
    stmt = Statement(
        tenant_id=env.t1, client_id=env.c1, source_type="alipay_csv",
        original_name="failed.csv", stored_path="/tmp/failed.csv",
        status="failed", error_message="boom",
    )
    db.add(stmt)
    db.commit()
    sid = stmt.id
    db.close()
    data = env.client.get(f"/api/v1/statements/{sid}/progress", headers=op,
                          params={"client_id": env.c1}).json()
    assert data["status"] == "failed"
    assert data["steps"][1]["status"] == "failed"


def test_table_reader_missing_cells():
    mapping = {"date": 0, "amount": 9}  # 越界列
    rows = table_reader.extract_by_map(
        [["交易日期", "金额"], ["2026-11-01", "1.00"]], 0, mapping
    )
    assert rows == []
