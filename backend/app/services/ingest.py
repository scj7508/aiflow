import time
from pathlib import Path

from sqlalchemy.orm import Session

from ..models import AuditLog, BankAccount, ReviewTask, Statement, Transaction
from .categorizer import apply_categories
from .parsers.registry import extract_with_chain
from .validator import (
    check_balance_continuity,
    check_statement_balance,
    find_duplicates,
    find_internal_transfers,
)


def process_statement(db: Session, statement: Statement) -> dict:
    """解析单个账单文件：三级抽取 → 硬校验 → 分类 → 入库 → 生成复核任务。

    事务边界：解析写入放在 SAVEPOINT 内，失败时只回滚这批交易/复核任务，
    statement 的 failed 状态单独提交，绝不会出现"失败却已入库"的脏数据。
    """
    statement.status = "parsing"
    statement.error_message = None
    db.commit()

    started = time.perf_counter()
    try:
        with db.begin_nested():
            result = _do_parse(db, statement, started)
    except Exception as exc:
        db.rollback()  # savepoint 内容作废；parsing 状态此前已提交
        statement = db.get(Statement, statement.id) or statement
        statement.status = "failed"
        statement.error_message = str(exc)[:1000]
        db.commit()
        raise
    db.commit()
    return result


def _do_parse(db: Session, statement: Statement, started: float) -> dict:
    path = Path(statement.stored_path)
    result = extract_with_chain(path, statement.source_type, db, statement.tenant_id)
    parse_ms = int((time.perf_counter() - started) * 1000)

    raw_rows = result.rows
    issues = check_balance_continuity(raw_rows)
    duplicates = find_duplicates(raw_rows)
    internal_transfers = find_internal_transfers(raw_rows)

    # 期初余额全量等式校验：账户登记了 opening_balance 且行内含余额时启用
    account = (
        db.query(BankAccount)
        .filter(
            BankAccount.id == statement.account_id,
            BankAccount.tenant_id == statement.tenant_id,
        )
        .first()
        if statement.account_id
        else None
    )
    if account is not None and account.opening_balance is not None and raw_rows:
        closing = next((r.balance for r in reversed(raw_rows) if r.balance is not None), None)
        if closing is not None:
            issues += check_statement_balance(raw_rows, account.opening_balance, closing)

    tx_rows = []
    for row in raw_rows:
        tx = Transaction(
            tenant_id=statement.tenant_id,
            client_id=statement.client_id,
            statement_id=statement.id,
            tx_date=row.tx_date,
            summary=row.summary or "",
            counterparty=row.counterparty or "",
            counterparty_account=row.counterparty_account,
            pay_method=row.pay_method,
            order_no=row.order_no,
            direction=row.direction,
            amount=abs(row.amount),
            fee=row.fee,
            balance=row.balance,
            source_row=row.source_row,
            source_page=row.source_page,
            extractor=result.extractor,
            template_id=result.template.id if result.template else None,
            raw=row.raw,
            status="confirmed",
        )
        db.add(tx)
        tx_rows.append(tx)

    db.flush()
    review_count = apply_categories(db, statement.tenant_id, tx_rows)

    # LLM 冷启动产出：生成候选模板待人工确认，确认后才正式沉淀
    if result.candidate and result.mapping and raw_rows and not issues:
        db.add(
            ReviewTask(
                tenant_id=statement.tenant_id,
                client_id=statement.client_id,
                statement_id=statement.id,
                issue_type="template_pending",
                detail=(
                    f"规则未命中，本地模型为新表版式生成列映射，抽取 {len(raw_rows)} 条，"
                    "余额连续性校验通过，待人工确认后沉淀为模板"
                ),
                suggestion="请核对表头列映射，确认后同类账单将自动按模板解析",
                payload={
                    "headers": result.headers,
                    "header_map": result.mapping,
                    "fingerprint": result.fingerprint,
                    "source_type": statement.source_type,
                    "row_count": len(raw_rows),
                },
                status="pending",
            )
        )
        review_count += 1
    elif result.candidate and (issues or not raw_rows):
        db.add(
            ReviewTask(
                tenant_id=statement.tenant_id,
                client_id=statement.client_id,
                statement_id=statement.id,
                issue_type="template_pending",
                detail="规则与本地模型均未能可靠解析该账单，需人工指定表头列映射",
                suggestion="请人工录入列映射后再启用模板",
                payload={
                    "headers": result.headers,
                    "fingerprint": result.fingerprint,
                    "source_type": statement.source_type,
                },
                status="pending",
            )
        )
        review_count += 1

    # 低置信交易进入分类复核
    for tx in tx_rows:
        if tx.status == "review":
            db.add(
                ReviewTask(
                    tenant_id=statement.tenant_id,
                    client_id=statement.client_id,
                    transaction_id=tx.id,
                    issue_type="category_uncertain",
                    detail=f"摘要「{tx.summary}」归类置信度 {tx.confidence}，低于阈值",
                    suggestion="请指定科目后确认入库",
                    status="pending",
                )
            )

    for issue in issues:
        db.add(
            ReviewTask(
                tenant_id=statement.tenant_id,
                client_id=statement.client_id,
                transaction_id=None,
                statement_id=statement.id,
                issue_type="balance_mismatch",
                detail=issue,
                status="pending",
            )
        )
        review_count += 1

    for left, right in duplicates:
        row = raw_rows[right]
        db.add(
            ReviewTask(
                tenant_id=statement.tenant_id,
                client_id=statement.client_id,
                issue_type="duplicate",
                statement_id=statement.id,
                detail=f"第 {raw_rows[left].source_row} 行与第 {row.source_row} 行疑似重复：同日期、同金额、同对手方",
                suggestion="合并为内部划转或保留两条",
                status="pending",
            )
        )
        review_count += 1

    # 内部划转识别：同日期、同金额、方向相反、对手方相同的成对交易
    for left, right in internal_transfers:
        db.add(
            ReviewTask(
                tenant_id=statement.tenant_id,
                client_id=statement.client_id,
                issue_type="internal_transfer",
                statement_id=statement.id,
                detail=(
                    f"第 {raw_rows[left].source_row} 行与第 {raw_rows[right].source_row} 行"
                    f"疑似内部划转（同日同额反向，对手方 {raw_rows[left].counterparty}）"
                ),
                suggestion="确认是否为账户间内部划转，避免计入收入与支出",
                status="pending",
            )
        )
        review_count += 1

    # 一个文件可能跨多个月：未显式指定账期时，按交易日期自动回填实际范围
    if not statement.period and raw_rows:
        dates = [r.tx_date for r in raw_rows if r.tx_date is not None]
        if dates:
            lo, hi = min(dates), max(dates)
            statement.period = lo.isoformat() if lo == hi else f"{lo.isoformat()} ~ {hi.isoformat()}"

    statement.status = "done"
    statement.row_count = len(raw_rows)
    statement.review_count = review_count
    statement.parse_ms = parse_ms
    db.add(
        AuditLog(
            tenant_id=statement.tenant_id,
            action="parse_statement",
            target=f"statement:{statement.id}",
            detail=(
                f"来源 {statement.source_type}，抽取方式 {result.extractor}，抽取 {len(raw_rows)} 条，"
                f"待复核 {review_count} 条，耗时 {parse_ms}ms"
            ),
        )
    )
    return {
        "rows": len(raw_rows),
        "reviews": review_count,
        "issues": issues,
        "internal_transfers": len(internal_transfers),
        "extractor": result.extractor,
    }
