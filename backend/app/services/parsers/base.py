from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import List


@dataclass
class RawTransaction:
    tx_date: date
    summary: str
    counterparty: str
    direction: str
    amount: Decimal
    balance: Decimal | None = None
    order_no: str | None = None             # 商户单号/交易单号，强判重依据
    counterparty_account: str | None = None
    pay_method: str | None = None           # 支付方式/收付款账户
    fee: Decimal | None = None
    source_row: int | None = None
    source_page: int | None = None  # PDF 页码，从 1 开始
    raw: dict | None = None


class Extractor(ABC):
    """抽取器统一接口：规则实现与未来的 LLM 实现可插拔替换。"""

    source_type: str = ""

    def supports(self, source_type: str) -> bool:
        return source_type == self.source_type

    @abstractmethod
    def extract(self, path: Path) -> List[RawTransaction]:
        ...


def find_header(lines: list[str], required: list[str], max_scan: int = 60) -> tuple[int, list[str]]:
    """在前若干行中定位表头行，返回 (行索引, 按逗号切分的列名)。"""
    import csv
    import io

    for idx, line in enumerate(lines[:max_scan]):
        cells = next(csv.reader(io.StringIO(line)), [])
        joined = "|".join(cells)
        if all(any(key in cell for cell in cells) for key in required):
            return idx, [c.strip().lstrip("\ufeff") for c in cells]
    raise ValueError(f"未找到表头，期望包含: {required}")


def col_index(headers: list[str], *keywords: str) -> int | None:
    for i, name in enumerate(headers):
        if any(k in name for k in keywords):
            return i
    return None
