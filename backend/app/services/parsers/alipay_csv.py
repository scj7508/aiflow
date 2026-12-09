import csv
import io
from pathlib import Path
from typing import List

from ...utils.encoding import detect_encoding, normalize_direction, parse_date
from ...utils.money import parse_amount
from .base import Extractor, RawTransaction, col_index, find_header


class AlipayCsvExtractor(Extractor):
    """支付宝账单：GBK 编码，前置说明行，固定列结构。"""

    source_type = "alipay_csv"

    def extract(self, path: Path) -> List[RawTransaction]:
        enc = detect_encoding(path)
        text = path.read_text(encoding=enc, errors="replace")
        lines = text.splitlines()
        header_idx, headers = find_header(lines, ["交易时间", "金额"])

        i_date = col_index(headers, "交易时间")
        i_cat = col_index(headers, "交易分类")
        i_party = col_index(headers, "交易对方")
        i_summary = col_index(headers, "商品说明", "商品")
        i_dir = col_index(headers, "收/支", "收支")
        i_amount = col_index(headers, "金额")
        i_status = col_index(headers, "交易状态")
        i_balance = col_index(headers, "余额")
        i_order = col_index(headers, "交易号", "商户单号", "订单号")
        i_account = col_index(headers, "对方账号")
        i_pay = col_index(headers, "收付款方式", "付款方式")

        rows: List[RawTransaction] = []
        reader = csv.reader(io.StringIO("\n".join(lines[header_idx + 1 :])))
        for offset, row in enumerate(reader, start=header_idx + 2):
            if not row or not any(c.strip() for c in row):
                continue
            if "总额" in row[0] or "合计" in row[0]:
                continue

            def cell(idx):
                return row[idx].strip() if idx is not None and idx < len(row) else ""

            tx_date = parse_date(cell(i_date))
            if tx_date is None:
                continue
            direction = normalize_direction(cell(i_dir))
            if direction == "" and "退款" in cell(i_cat):
                direction = "income"

            raw_amount = cell(i_amount)
            try:
                amount = parse_amount(raw_amount)
            except ValueError:
                continue

            summary = cell(i_summary)
            if not summary:
                summary = cell(i_cat)
            if i_status is not None and "失败" in cell(i_status):
                continue

            rows.append(
                RawTransaction(
                    tx_date=tx_date,
                    summary=summary,
                    counterparty=cell(i_party),
                    direction=direction or "expense",
                    amount=amount,
                    balance=parse_amount(cell(i_balance)) if cell(i_balance) else None,
                    order_no=cell(i_order) or None,
                    counterparty_account=cell(i_account) or None,
                    pay_method=cell(i_pay) or None,
                    source_row=offset,
                    raw={"row": row, "headers": headers},
                )
            )
        return rows
