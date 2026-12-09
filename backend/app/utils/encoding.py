from pathlib import Path

from .money import parse_amount

ENCODINGS = ("utf-8-sig", "gbk", "gb18030")


def detect_encoding(path: Path) -> str:
    """按优先级尝试解码，返回第一个能完整解码前 64KB 的编码。"""
    sample = path.read_bytes()[:65536]
    for enc in ENCODINGS:
        try:
            sample.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "gb18030"


def read_text_lines(path: Path) -> list[str]:
    enc = detect_encoding(path)
    return path.read_text(encoding=enc, errors="replace").splitlines()


def parse_date(text: str):
    """支持 2026-11-03 / 2026/11/03 / 20261103 / 2026年11月3日。"""
    from datetime import date
    import re

    if not text:
        return None
    text = str(text).strip()
    m = re.search(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"(\d{4})(\d{2})(\d{2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def period_bounds(period: str | None):
    """把旧参数 YYYY-MM 转成 [start, end) 日期区间；非法值返回 None。

    PostgreSQL 的 Date 列不支持 LIKE，统一用范围过滤（且能命中索引）。
    """
    if not period:
        return None
    from datetime import date

    try:
        parts = str(period).strip()[:7].split("-")
        year, month = int(parts[0]), int(parts[1])
        start = date(year, month, 1)
        end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        return start, end
    except (ValueError, IndexError, TypeError):
        return None


def normalize_direction(value: str) -> str:
    """把账单里的收/支字段归一为 income / expense / internal。"""
    text = str(value or "").strip()
    if text in ("收入", "收款", "入账", "收", "credit", "Credit"):
        return "income"
    if text in ("支出", "付款", "消费", "支", "debit", "Debit"):
        return "expense"
    if "内部" in text or "转账" in text:
        return "internal"
    return ""
