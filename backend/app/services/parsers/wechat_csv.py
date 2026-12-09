import csv
import io
from pathlib import Path
from typing import List

from ...utils.encoding import detect_encoding, normalize_direction, parse_date
from ...utils.money import parse_amount
from .base import Extractor, RawTransaction, col_index, find_header


class WechatCsvExtractor(Extractor):
    """微信支付账单：UTF-8 BOM，前置说明行，列名为 金额(元)。"""

    source_type = "wechat_csv"

    def extract(self, path: Path) -> List[RawTransaction]:
        enc = detect_encoding(path)
        text = path.read_text(encoding=enc, errors="replace").lstrip("\ufeff")
        lines = text.splitlines()
        header_idx, headers = find_header(lines, ["交易时间", "金额"])

        i_date = col_index(headers, "交易时间")
        i_item = col_index(headers, "项目")
        i_party = col_index(headers, "交易对方")
        i_summary = col_index(headers, "商品", "商品说明")
        i_dir = col_index(headers, "收/支", "收支")
        i_amount = col_index(headers, "金额")
        i_status = col_index(headers, "当前状态", "交易状态")
        i_balance = col_index(headers, "余额")
        i_order = col_index(headers, "商户单号", "交易单号", "订单号")
        i_pay = col_index(headers, "支付方式", "付款方式")

        rows: List[RawTransaction] = []
        reader = csv.reader(io.StringIO("\n".join(lines[header_idx + 1 :])))
        for offset, row in enumerate(reader, start=header_idx + 2):
            if not row or not any(c.strip() for c in row):
                continue
            if "合计" in row[0] or "总计" in row[0]:
                continue

            def cell(idx):
                return row[idx].strip() if idx is not None and idx < len(row) else ""

            tx_date = parse_date(cell(i_date))
            if tx_date is None:
                continue
            if i_status is not None and any(k in cell(i_status) for k in ("已失败", "已退款", "退款成功")):
                continue

            raw_amount = cell(i_amount).replace("¥", "").replace("￥", "")
            try:
                amount = parse_amount(raw_amount)
            except ValueError:
                continue

            summary = cell(i_summary) or cell(i_item)
            rows.append(
                RawTransaction(
                    tx_date=tx_date,
                    summary=summary,
                    counterparty=cell(i_party),
                    direction=normalize_direction(cell(i_dir)) or "expense",
                    amount=amount,
                    balance=parse_amount(cell(i_balance)) if cell(i_balance) else None,
                    order_no=cell(i_order) or None,
                    pay_method=cell(i_pay) or None,
                    source_row=offset,
                    raw={"row": row, "headers": headers},
                )
            )
        return rows
