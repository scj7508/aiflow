from decimal import Decimal

from .parsers.base import RawTransaction


def check_balance_continuity(rows: list[RawTransaction]) -> list[str]:
    """逐行余额连续性：本行余额 - 上行余额 应等于本行收支金额。"""
    issues = []
    prev_balance = None
    for row in rows:
        if row.balance is None:
            prev_balance = None
            continue
        if prev_balance is not None:
            signed = row.amount if row.direction == "income" else -abs_amount(row.amount)
            expected = (prev_balance + signed).quantize(Decimal("0.01"))
            delta = row.balance - expected
            if abs(delta) > Decimal("0.01"):
                issues.append(
                    f"第 {row.source_row} 行余额不连续：期望 {expected}，实际 {row.balance}，差额 {delta}"
                )
        prev_balance = row.balance
    return issues


def abs_amount(value: Decimal) -> Decimal:
    return abs(value)


def check_statement_balance(rows: list[RawTransaction], opening: Decimal, closing: Decimal) -> list[str]:
    """余额等式：期末 - 期初 = 收入合计 - 支出合计。"""
    income = sum(
        (abs_amount(r.amount) for r in rows if r.direction == "income"), Decimal("0.00")
    )
    expense = sum(
        (abs_amount(r.amount) for r in rows if r.direction == "expense"), Decimal("0.00")
    )
    expected = closing - opening
    actual = income - expense
    if abs(expected - actual) > Decimal("0.01"):
        return [f"余额等式不成立：期末-期初={expected}，收入-支出={actual}，差额={actual - expected}"]
    return []


def find_duplicates(rows: list[RawTransaction]) -> list[tuple[int, int]]:
    """疑似重复识别：优先按商户单号/交易单号强判重；无单号退回「同日期+同金额+同对手方」。"""
    seen: dict = {}
    seen_order: dict = {}
    duplicates = []
    for i, row in enumerate(rows):
        if row.order_no:
            if row.order_no in seen_order:
                duplicates.append((seen_order[row.order_no], i))
            else:
                seen_order[row.order_no] = i
            continue
        key = (row.tx_date, row.amount, row.counterparty)
        if key in seen:
            duplicates.append((seen[key], i))
        else:
            seen[key] = i
    return duplicates


def find_internal_transfers(rows: list[RawTransaction]) -> list[tuple[int, int]]:
    """内部划转识别：同日期、同金额、方向相反、对手方相同的成对交易。

    对手方为空不配对，避免大量无对手方交易被误判为内部划转。
    """
    buckets: dict[tuple, dict[str, list[int]]] = {}
    pairs: list[tuple[int, int]] = []
    for i, row in enumerate(rows):
        counterparty = (row.counterparty or "").strip()
        if not counterparty:
            continue
        direction = "income" if row.direction == "income" else "expense"
        key = (row.tx_date, abs_amount(row.amount), counterparty)
        bucket = buckets.setdefault(key, {"income": [], "expense": []})
        opposite = "expense" if direction == "income" else "income"
        if bucket[opposite]:
            j = bucket[opposite].pop(0)
            pairs.append((min(i, j), max(i, j)))
        else:
            bucket[direction].append(i)
    return pairs
