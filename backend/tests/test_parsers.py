import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.services.parsers.alipay_csv import AlipayCsvExtractor  # noqa: E402
from backend.app.services.parsers.wechat_csv import WechatCsvExtractor  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_alipay():
    rows = AlipayCsvExtractor().extract(FIXTURES / "alipay_sample.csv")
    assert len(rows) == 6, len(rows)
    assert rows[0].amount == Decimal("12800.00")
    assert rows[0].direction == "income"
    assert "服务费" in rows[0].summary
    assert rows[3].direction == "income"


def test_wechat():
    rows = WechatCsvExtractor().extract(FIXTURES / "wechat_sample.csv")
    assert len(rows) == 5, len(rows)
    assert rows[0].amount == Decimal("328.50")
    assert rows[1].direction == "expense"
    assert rows[2].direction == "income"


def test_bank_excel_first_row_not_dropped():
    """表头在第 1 行时，首条数据行不能被吞掉（row_no 偏移回归测试）。"""
    import tempfile

    from openpyxl import Workbook

    from backend.app.services.parsers.bank_excel import BankExcelExtractor

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bank.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.append(["交易日期", "摘要", "交易金额", "余额", "收支", "对方户名"])
        ws.append(["2026-11-01", "货款回款", "12800.00", "62800.00", "收入", "星辰科技"])
        ws.append(["2026-11-03", "办公用品", "328.50", "62471.50", "支出", "得力办公"])
        wb.save(path)

        rows = BankExcelExtractor().extract(path)

    assert len(rows) == 2, len(rows)
    assert rows[0].amount == Decimal("12800.00")
    assert rows[0].direction == "income"
    assert rows[0].balance == Decimal("62800.00")
    assert rows[0].source_row == 2
    assert rows[1].amount == Decimal("328.50")
    assert rows[1].direction == "expense"


if __name__ == "__main__":
    test_alipay()
    test_wechat()
    test_bank_excel_first_row_not_dropped()
    print("parser tests passed")
