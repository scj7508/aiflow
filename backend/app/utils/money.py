from decimal import Decimal, InvalidOperation

import re

AMOUNT_PATTERN = re.compile(r"[-+]?\d[\d,]*\.\d{1,2}|[-+]?\d[\d,]*")


def parse_amount(value) -> Decimal:
    """把账单里的金额文本安全地转成 Decimal，禁止经过 float。"""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        # 不允许 float 参与金额运算，若外部传入则按字符串量化处理
        return Decimal(str(value)).quantize(Decimal("0.01"))
    if value is None:
        raise ValueError("金额为空")

    text = str(value).strip().replace(",", "").replace("￥", "").replace("¥", "")
    text = text.replace(" ", "").replace("\u00a0", "")
    if text in ("", "-", "--"):
        raise ValueError("金额为空")
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"无法解析金额: {value!r}") from exc


def first_amount(text: str) -> Decimal | None:
    """从混合文本中提取第一个金额。"""
    if not text:
        return None
    match = AMOUNT_PATTERN.search(str(text))
    if not match:
        return None
    try:
        return parse_amount(match.group())
    except ValueError:
        return None


def abs_amount(value: Decimal) -> Decimal:
    return abs(value)


def fmt(value: Decimal | None) -> str:
    return "" if value is None else f"{value:.2f}"
