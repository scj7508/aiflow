"""解析链路单测：表格读取、模板指纹、三级编排、LLM 映射纠正、PDF 溯源。"""
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from openpyxl import Workbook

from backend.app import config
from backend.app.models import Template
from backend.app.services import templates
from backend.app.services.parsers import llm_extractor, registry
from backend.app.services.parsers import table_reader
from backend.app.services.parsers.alipay_csv import AlipayCsvExtractor
from backend.app.services.parsers.bank_excel import BankExcelExtractor
from backend.app.services.parsers.bank_pdf import BankPdfExtractor
from backend.app.services.parsers.base import col_index, find_header
from backend.app.services.parsers.wechat_csv import WechatCsvExtractor

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HEADERS = ["交易日期", "摘要", "交易金额", "余额", "收支", "对方户名"]
DATA = [
    HEADERS,
    ["2026-11-01", "货款", "1000.00", "51000.00", "收入", "星辰科技"],
    ["2026-11-02", "办公", "200.00", "50800.00", "支出", "得力"],
    ["合计", "", "1200.00", "", "", ""],
    ["2026-11-03", "失败交易", "50.00", "50750.00", "支出", "某商户"],
    ["", "", "", "", "", ""],
    ["2026/11/04", "退款", "-30.00", "50780.00", "收入", "某平台"],
]


def test_base_helpers():
    assert find_header(["a,b", "交易时间,金额", "2026-11-01,1"], ["交易时间", "金额"]) == (1, ["交易时间", "金额"])
    with pytest.raises(ValueError):
        find_header(["a,b"], ["日期"])
    assert col_index(HEADERS, "金额", "交易金额") == 2
    assert col_index(HEADERS, "不存在") is None


def test_read_table_and_header_detection(tmp_path):
    csv_path = tmp_path / "a.csv"
    csv_path.write_bytes(("日期,摘要,金额,余额,收支,对方\n" +
                          "2026-11-01,x,1.00,2.00,收入,y\n").encode("utf-8-sig"))
    rows = table_reader.read_table(csv_path)
    assert rows[0][0] == "日期"
    idx, headers = table_reader.find_header_row(rows)
    assert idx == 0 and headers[0] == "日期"

    xlsx = tmp_path / "a.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    ws.append(DATA[1])
    wb.save(xlsx)
    assert table_reader.read_table(xlsx)[1][0] == "2026-11-01"
    assert table_reader.read_table_with_pages(xlsx)[1][0] == 1
    with pytest.raises(ValueError):
        table_reader.read_table(tmp_path / "a.json")

    # 无有效表头时抛错
    with pytest.raises(ValueError):
        table_reader.find_header_row([["无", "关", "字"]])


def test_resolve_map_and_extract():
    mapping = table_reader.resolve_header_map(HEADERS)
    assert table_reader.is_map_valid(mapping)
    assert mapping["date"] == 0 and mapping["amount"] == 2 and mapping["balance"] == 3
    assert not table_reader.is_map_valid({"date": 0})
    assert not table_reader.is_map_valid({"amount": 1})

    rows = table_reader.extract_by_map(DATA, 0, mapping, "bank_excel")
    assert len(rows) == 4  # 跳过空行与合计行；摘要含"失败"不影响，只有状态列才过滤
    assert rows[0].amount == Decimal("1000.00") and rows[0].source_row == 2
    assert rows[3].direction == "income" and rows[3].tx_date == date(2026, 11, 4)

    two_col = ["交易日期", "摘要", "收入金额", "支出金额"]
    m2 = table_reader.resolve_header_map(two_col)
    out = table_reader.extract_by_map(
        [two_col, ["2026-11-05", "工资", "500.00", ""], ["2026-11-06", "餐费", "", "30.00"]],
        0, m2, "bank_excel",
    )
    assert out[0].direction == "income" and out[1].direction == "expense"


def test_template_fingerprint_and_lookup(env):
    assert templates.normalize_header("交易日期！") == "交易日期"
    fp = templates.compute_fingerprint(HEADERS)
    assert fp == templates.compute_fingerprint(HEADERS)
    assert fp != templates.compute_fingerprint(HEADERS[::-1])
    assert templates.header_similarity(HEADERS, HEADERS) == 1.0
    assert templates.header_similarity([], []) == 0.0

    db = env.Session()
    assert templates.find_template(db, env.t1, "bank_excel", fp, HEADERS) is None
    tpl = templates.save_template(db, env.t1, "bank_excel", "T", fp, HEADERS,
                                  table_reader.resolve_header_map(HEADERS),
                                  confirmed=True, origin="keyword")
    db.flush()
    assert templates.find_template(db, env.t1, "bank_excel", fp, HEADERS).id == tpl.id
    assert templates.find_template(db, env.t2, "bank_excel", fp, HEADERS) is None
    assert templates.find_template(db, env.t1, "bank_pdf", fp, HEADERS) is None
    # 相似兜底
    near = ["交易日期", "摘要", "交易金额", "账户余额", "收支", "对方户名"]
    assert templates.find_template(db, env.t1, "bank_excel", "nope", near) is not None
    templates.record_hit(db, tpl)
    assert tpl.hit_count == 1 and tpl.last_hit_at is not None
    db.commit()
    db.close()


def test_chain_tiers_and_source_detection(env, tmp_path, monkeypatch):
    # ① 规则命中 → 沉淀模板 → 模板命中
    xlsx_path = tmp_path / "bank.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    ws.append(DATA[1])
    wb.save(xlsx_path)
    db = env.Session()
    result = registry.extract_with_chain(xlsx_path, "bank_excel", db, env.t1)
    assert result.extractor == "keyword" and len(result.rows) == 1
    assert db.query(Template).filter(Template.tenant_id == env.t1).count() == 1

    result2 = registry.extract_with_chain(xlsx_path, "bank_excel", db, env.t1)
    assert result2.extractor == "template" and result2.template is not None
    # 无 db 时走兼容入口
    assert len(registry.extract(xlsx_path, "bank_excel")) == 1

    csv_path = tmp_path / "bank.csv"
    csv_path.write_text(
        "交易日期,摘要,交易金额,余额,收支,对方户名\n2026-11-01,货款,1000.00,51000.00,收入,星辰科技\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        registry.get_extractor("unknown")

    # 来源识别：文件名 + 表头特征
    assert registry.detect_source_type(csv_path, original_name="微信账单.csv") == "wechat_csv"
    wechat = tmp_path / "weird.csv"
    wechat.write_text("交易时间,商户单号,支付方式,金额(元)\n2026-11-01,1,微信,1.00\n", encoding="utf-8")
    assert registry.detect_source_type(wechat, original_name="random.csv") == "wechat_csv"
    ali = tmp_path / "ali.csv"
    ali.write_text("交易时间,交易分类,商品说明,收/付款方式,金额\n2026-11-01,餐饮,饭,支付宝,1.00\n", encoding="utf-8")
    assert registry.detect_source_type(ali, original_name="random.csv") == "alipay_csv"
    with pytest.raises(ValueError):
        registry.detect_source_type(tmp_path / "a.bin")
    db.close()


def test_llm_mapping_helpers():
    samples = [
        ["2026-11-01", "货款", "100.00", "5100.00", "收入", "星辰"],
        ["2026-11-02", "办公", "20.00", "5080.00", "支出", "得力"],
        ["2026-11-03", "餐费", "30.00", "5050.00", "支出", "餐厅"],
    ]
    assert llm_extractor._direction_columns(samples, 6) == [4]
    assert llm_extractor._balance_amount_columns(samples, 6) == (3, 2)
    assert llm_extractor._balance_amount_columns(samples[:1], 6) == (None, None)

    mapping = {"date": 0, "amount": 3, "balance": 2, "summary": 4,
               "counterparty": 5, "direction": 1, "income": None, "expense": None,
               "status": None, "category": None}
    fixed = llm_extractor._refine_mapping(mapping, HEADERS, samples)
    assert fixed["direction"] == 4 and fixed["balance"] == 3 and fixed["amount"] == 2
    assert llm_extractor._extract_json('```json\n{"date": 0}\n```') == {"date": 0}
    assert llm_extractor._extract_json('前缀 {"date": 1} 后缀') == {"date": 1}
    with pytest.raises(ValueError):
        llm_extractor._extract_json("not json")
    assert llm_extractor._header_to_index(None, HEADERS) is None
    assert llm_extractor._header_to_index("null", HEADERS) is None
    assert llm_extractor._header_to_index("3", HEADERS) == 3
    assert llm_extractor._header_to_index("99", HEADERS) is None
    assert llm_extractor._header_to_index("摘要", HEADERS) == 1
    assert llm_extractor._header_to_index("摘要呀", HEADERS) == 1
    assert llm_extractor._header_to_index("无此列", HEADERS) is None


class _FakeResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return {"response": '{"date":0,"amount":2,"balance":3,"summary":1,'
                            '"counterparty":5,"direction":4,"status":null,'
                            '"category":null,"income":null,"expense":null}'}


class _FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, *args, **kwargs):
        return _FakeResponse()


def test_llm_propose_and_whitelist(monkeypatch):
    monkeypatch.setattr(llm_extractor.httpx, "Client", _FakeClient)
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://ollama:11434")
    ext = llm_extractor.LlmExtractor()
    mapping = ext.propose_mapping(HEADERS, [
        ["2026-11-01", "货款", "100.00", "5100.00", "收入", "星辰"],
        ["2026-11-02", "办公", "20.00", "5080.00", "支出", "得力"],
    ])
    assert mapping["date"] == 0 and mapping["balance"] == 3

    monkeypatch.setattr(config, "LLM_BASE_URL", "https://api.example.com")
    with pytest.raises(ValueError, match="拒绝调用非本地模型地址"):
        ext.propose_mapping(HEADERS, [])
    monkeypatch.setattr(config, "LLM_BASE_URL", "ftp://ollama:11434")
    with pytest.raises(ValueError):
        ext.propose_mapping(HEADERS, [])


def test_llm_fallback_chain_and_pdf():
    novel = FIXTURES / "novel_bank_csv.csv"
    if novel.exists():
        assert registry.detect_source_type(novel) in ("alipay_csv", "wechat_csv")
    pdf_text = FIXTURES / "bank_text.pdf"
    if pdf_text.exists():
        rows = BankPdfExtractor().extract(pdf_text)
        assert isinstance(rows, list)
        assert all(r.source_page is not None for r in rows)
    scanned = FIXTURES / "bank_scanned.pdf"
    if scanned.exists():
        assert isinstance(BankPdfExtractor().extract(scanned), list)


def test_source_parsers_edge_cases():
    for extractor in (AlipayCsvExtractor(), WechatCsvExtractor()):
        assert extractor.source_type in ("alipay_csv", "wechat_csv")
        assert extractor.supports(extractor.source_type)
        assert not extractor.supports("other")
    assert BankExcelExtractor().supports("bank_excel")
    assert len(AlipayCsvExtractor().extract(FIXTURES / "alipay_sample.csv")) == 6
    assert len(WechatCsvExtractor().extract(FIXTURES / "wechat_sample.csv")) == 5
