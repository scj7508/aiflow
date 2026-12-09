from pathlib import Path
from typing import List

from openpyxl import load_workbook

from ...utils.encoding import normalize_direction, parse_date
from ...utils.money import parse_amount
from .base import Extractor, RawTransaction


class BankExcelExtractor(Extractor):
    """银行 Excel 流水：自动定位表头行，按列名映射到统一字段。"""

    source_type = "bank_excel"

    def extract(self, path: Path) -> List[RawTransaction]:
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active

        header_row = None
        headers = []
        for row in ws.iter_rows(min_row=1, max_row=30, values_only=True):
            cells = [str(c).strip() if c is not None else "" for c in row]
            joined = "|".join(cells)
            if ("日期" in joined or "时间" in joined) and ("金额" in joined or "发生额" in joined):
                header_row = row
                headers = cells
                break
        if header_row is None:
            raise ValueError("未找到银行流水表头，需包含日期与金额列")

        def idx(*keywords):
            for i, h in enumerate(headers):
                if any(k in h for k in keywords):
                    return i
            return None

        i_date = idx("交易日期", "日期", "时间")
        i_summary = idx("摘要", "用途", "备注", "交易描述")
        i_party = idx("对方户名", "交易对方", "对方名称", "对方账户名称")
        i_amount = idx("交易金额", "金额", "发生额")
        i_dir = idx("收/支", "收支", "借贷", "方向")
        i_balance = idx("余额", "账户余额")
        i_in = idx("收入金额", "贷方发生额")
        i_out = idx("支出金额", "借方发生额")
        header_index = ws.iter_rows(min_row=1, max_row=30, values_only=True)
        row_no = 1
        for r in header_index:
            row_no += 1
            cells = [str(c).strip() if c is not None else "" for c in r]
            if "|".join(cells) == "|".join(headers):
                break

        # 上一段循环结束时 row_no == 表头行号 + 1，即第一条数据行号；
        # 从这里开始读即可。此前误用 row_no + 1，会吞掉首条交易。
        rows: List[RawTransaction] = []
        for offset, row in enumerate(
            ws.iter_rows(min_row=row_no, values_only=True), start=row_no
        ):
            if not row or not any(c is not None and str(c).strip() for c in row):
                continue

            def cell(i):
                return row[i] if i is not None and i < len(row) else ""

            tx_date = parse_date(str(cell(i_date)))
            if tx_date is None:
                continue

            raw_amount = cell(i_amount)
            if (raw_amount is None or str(raw_amount).strip() == "") and (i_in is not None or i_out is not None):
                raw_amount = cell(i_in) or cell(i_out)
            try:
                amount = parse_amount(raw_amount)
            except ValueError:
                continue

            direction = normalize_direction(str(cell(i_dir)))
            if not direction:
                direction = "income" if i_in is not None and cell(i_in) else "expense"

            try:
                balance = parse_amount(cell(i_balance)) if str(cell(i_balance)).strip() else None
            except ValueError:
                balance = None

            rows.append(
                RawTransaction(
                    tx_date=tx_date,
                    summary=str(cell(i_summary)),
                    counterparty=str(cell(i_party)),
                    direction=direction,
                    amount=amount,
                    balance=balance,
                    source_row=offset,
                    raw={"row": list(row), "headers": headers},
                )
            )
        wb.close()
        return rows
