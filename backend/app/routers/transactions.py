from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..dependencies import get_owned_client
from ..models import Transaction
from ..schemas import TransactionOut
from .. import security
from ..utils.encoding import period_bounds
from ..utils.money import fmt

router = APIRouter(prefix="/transactions", tags=["transactions"])


def to_out(row: Transaction) -> TransactionOut:
    """显式构造响应，避免 Pydantic 拒绝 Decimal 直转字符串。"""
    return TransactionOut(
        id=row.id,
        statement_id=row.statement_id,
        tx_date=row.tx_date,
        summary=row.summary,
        counterparty=row.counterparty,
        counterparty_account=row.counterparty_account,
        pay_method=row.pay_method,
        order_no=row.order_no,
        direction=row.direction,
        amount=fmt(row.amount),
        balance=fmt(row.balance),
        category=row.category,
        confidence=str(row.confidence) if row.confidence is not None else None,
        status=row.status,
        source_row=row.source_row,
        source_page=row.source_page,
        extractor=row.extractor,
        template_id=row.template_id,
        reviewed_at=row.reviewed_at,
    )


class TransactionList(BaseModel):
    total: int
    items: list[TransactionOut]


@router.get("", response_model=TransactionList)
def list_transactions(
    client_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
    period: str | None = None,  # 兼容旧调用，新前端使用交易日期范围
    direction: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    size: int = 50,
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    page = max(1, page)
    size = max(1, min(size, 200))  # 防止一次拉全表
    query = db.query(Transaction).filter(
        Transaction.tenant_id == user.tenant_id,
        Transaction.client_id == client_id,
    )
    # 按交易日期过滤：一个账单文件可跨多个月，归属由每行 tx_date 决定
    if start_date:
        query = query.filter(Transaction.tx_date >= start_date.strip())
    if end_date:
        query = query.filter(Transaction.tx_date <= end_date.strip())
    bounds = period_bounds(period)
    if bounds:
        query = query.filter(Transaction.tx_date >= bounds[0], Transaction.tx_date < bounds[1])
    if direction:
        query = query.filter(Transaction.direction == direction)
    if keyword:
        query = query.filter(
            Transaction.summary.like(f"%{keyword}%")
            | Transaction.counterparty.like(f"%{keyword}%")
        )

    total = query.count()
    rows = query.order_by(Transaction.tx_date.desc(), Transaction.id.desc()).offset((page - 1) * size).limit(size).all()
    items = [to_out(row) for row in rows]
    return TransactionList(total=total, items=items)


@router.get("/{transaction_id}", response_model=TransactionOut)
def get_transaction(
    transaction_id: int,
    client_id: int,
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    row = (
        db.query(Transaction)
        .filter(
            Transaction.id == transaction_id,
            Transaction.tenant_id == user.tenant_id,
            Transaction.client_id == client_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="交易不存在")
    return to_out(row)
