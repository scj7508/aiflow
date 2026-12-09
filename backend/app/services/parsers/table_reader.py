"""通用表格读取：把 CSV/Excel 归一为二维字符串表格，并支持按列映射抽取。

这是模板命中和 LLM 冷启动两条路径共用的抽取引擎。
规则路径仍走各来源专用解析器，保持既有行为不变。
"""
from pathlib import Path

from openpyxl import load_workbook

from ...utils.encoding import detect_encoding, normalize_direction, parse_date
from ...utils.money import parse_amount
from .base import RawTransaction

BROAD_HEADER_HINTS = [
    "日期", "时间", "金额", "发生额", "余额", "摘要", "用途", "备注", "对方",
    "交易", "收支", "借贷", "方向", "项目", "状态", "分类", "说明", "商户", "账户",
]

FIELD_KEYWORDS = {
    "date": ["交易日期", "交易时间", "日期", "时间", "记账日", "入账日期"],
    # 收支分列必须先于通用 amount 匹配，否则"收入金额"被 amount 抢占、方向误判为支出
    "income": ["收入金额", "贷方发生额", "收入"],
    "expense": ["支出金额", "借方发生额", "支出"],
    "amount": ["交易金额", "金额(元)", "金额", "发生额"],
    "balance": ["账户余额", "余额"],
    "summary": ["商品说明", "交易描述", "摘要", "用途", "备注", "商品", "项目"],
    "counterparty": ["对方户名", "对方账户名称", "对方名称", "交易对方", "对方"],
    "direction": ["收/支", "收支", "资金收付", "借贷", "方向"],
    "status": ["交易状态", "当前状态", "状态"],
    "category": ["交易分类", "分类"],
    # 附加字段放在基础字段之后，避免宽泛关键词抢占（如"账号"抢"账户余额"）
    "order_no": ["商户单号", "交易单号", "交易号", "订单号", "交易流水号"],
    "counterparty_account": ["对方账号"],
    "pay_method": ["收付款方式", "支付方式", "付款方式"],
}


def read_table(path: Path) -> list[list[str]]:
    """读取 CSV/TXT、Excel 或 PDF，返回全部行，单元格统一为字符串。"""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        wb = load_workbook(path, read_only=True, data_only=True)
        rows = [
            ["" if c is None else str(c).strip() for c in row]
            for row in wb.active.iter_rows(values_only=True)
        ]
        wb.close()
        return rows
    if suffix in (".csv", ".txt"):
        import csv
        import io
        text = path.read_text(encoding=detect_encoding(path), errors="replace").lstrip("\ufeff")
        return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]
    if suffix == ".pdf":
        from .pdf_reader import read_pdf_tables
        rows, _ = read_pdf_tables(path)
        return rows
    raise ValueError(f"不支持的表格格式: {suffix}")


def read_table_with_pages(path: Path) -> tuple[list[list[str]], dict[int, int]]:
    """读取表格并附带行号→页码映射（PDF 溯源用；非 PDF 页码恒为 1）。"""
    rows = read_table(path)
    if path.suffix.lower() == ".pdf":
        from .pdf_reader import read_pdf_tables
        return read_pdf_tables(path)
    return rows, {idx: 1 for idx in range(len(rows))}


def find_header_row(rows: list[list[str]], max_scan: int = 30) -> tuple[int, list[str]]:
    """定位表头行：关键词打分 + 「下一行是否为数据行」加权。

    OCR 扫描件的表头常被识别成乱码，单靠关键词会漏判；
    表头行的下一行通常是含日期的数据行，这个特征更稳定。
    """
    import re
    date_re = re.compile(r"\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}|\d{8}")

    best = None
    for idx, row in enumerate(rows[:max_scan]):
        cells = [c.strip().lstrip("\ufeff") for c in row]
        hits = sum(1 for c in cells if any(h in c for h in BROAD_HEADER_HINTS))
        # 下一行含日期 → 当前行很可能是表头，加权 2
        next_is_data = False
        if idx + 1 < len(rows):
            next_is_data = any(date_re.search(c) for c in rows[idx + 1])
        score = hits + (2 if next_is_data else 0)
        if best is None or score > best[0]:
            best = (score, idx, cells)
    if best is None or best[0] < 2:
        raise ValueError("未能定位表头行")
    return best[1], best[2]


def resolve_header_map(headers: list[str]) -> dict[str, int | None]:
    """按关键词把标准字段映射到列索引。未找到的字段为 None。"""
    mapping: dict[str, int | None] = {}
    used: set[int] = set()
    for field, keywords in FIELD_KEYWORDS.items():
        found = None
        for i, name in enumerate(headers):
            if i in used:
                continue
            if any(k in name for k in keywords):
                found = i
                break
        mapping[field] = found
        if found is not None:
            used.add(found)
    return mapping


def is_map_valid(mapping: dict[str, int | None]) -> bool:
    """至少要能定位日期和金额，才算可用映射。"""
    return mapping.get("date") is not None and (
        mapping.get("amount") is not None
        or mapping.get("income") is not None
        or mapping.get("expense") is not None
    )


def extract_by_map(
    rows: list[list[str]],
    header_idx: int,
    mapping: dict[str, int | None],
    source_type: str = "",
) -> list[RawTransaction]:
    """用列映射抽取交易，行为与各专用解析器保持一致（跳过合计行、失败状态行）。"""
    result: list[RawTransaction] = []

    def cell(row: list[str], field: str) -> str:
        i = mapping.get(field)
        return row[i].strip() if i is not None and i < len(row) else ""

    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not row or not any(c.strip() for c in row):
            continue
        first = row[0].strip() if row else ""
        if any(k in first for k in ("合计", "总额", "总计")):
            continue

        tx_date = parse_date(cell(row, "date"))
        if tx_date is None:
            continue

        status = cell(row, "status")
        if status and any(k in status for k in ("失败", "已退款", "退款成功", "已关闭")):
            continue

        raw_amount = cell(row, "amount")
        used_field = "amount"
        if not raw_amount and cell(row, "income"):
            raw_amount, used_field = cell(row, "income"), "income"
        if not raw_amount and cell(row, "expense"):
            raw_amount, used_field = cell(row, "expense"), "expense"
        try:
            amount = parse_amount(raw_amount)
        except ValueError:
            continue

        direction = normalize_direction(cell(row, "direction"))
        if not direction:
            if used_field == "income":
                direction = "income"
            elif used_field == "expense":
                direction = "expense"
            elif "退款" in cell(row, "category"):
                direction = "income"
            else:
                direction = "expense"

        summary = cell(row, "summary") or cell(row, "category")
        try:
            balance = parse_amount(cell(row, "balance")) if cell(row, "balance") else None
        except ValueError:
            balance = None
        try:
            fee = parse_amount(cell(row, "fee")) if cell(row, "fee") else None
        except ValueError:
            fee = None

        result.append(
            RawTransaction(
                tx_date=tx_date,
                summary=summary,
                counterparty=cell(row, "counterparty"),
                direction=direction,
                amount=amount,
                balance=balance,
                order_no=cell(row, "order_no") or None,
                counterparty_account=cell(row, "counterparty_account") or None,
                pay_method=cell(row, "pay_method") or None,
                fee=fee,
                source_row=offset,
                raw={"row": row, "headers": rows[header_idx], "source_type": source_type},
            )
        )
    return result
