from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..dependencies import get_owned_client
from ..models import ReviewTask, Transaction
from ..schemas import SummaryOut
from ..utils.encoding import period_bounds
from ..utils.money import fmt

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/summary", response_model=SummaryOut)
def summary(
    client_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
    period: str | None = None,  # 兼容旧调用，新前端使用交易日期范围
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    query = db.query(Transaction).filter(
        Transaction.tenant_id == user.tenant_id,
        Transaction.client_id == client_id,
        Transaction.status == "confirmed",
    )
    # 一个账单文件可能跨多个月，按每笔交易的日期过滤，而非文件所属账期
    if start_date:
        query = query.filter(Transaction.tx_date >= start_date.strip())
    if end_date:
        query = query.filter(Transaction.tx_date <= end_date.strip())
    bounds = period_bounds(period)
    if bounds:
        query = query.filter(Transaction.tx_date >= bounds[0], Transaction.tx_date < bounds[1])
    # 聚合下推到 SQL：不再把全部交易拉进内存做 Python 求和
    def total(direction: str) -> Decimal:
        return (
            query.with_entities(func.sum(Transaction.amount))
            .filter(Transaction.direction == direction)
            .scalar()
            or Decimal("0.00")
        )

    income = total("income")
    expense = total("expense")
    cat_rows = (
        query.with_entities(Transaction.category, func.sum(Transaction.amount))
        .filter(Transaction.direction == "expense", Transaction.category.isnot(None))
        .group_by(Transaction.category)
        .all()
    )
    by_cat = {category: amount for category, amount in cat_rows}

    review_count = (
        db.query(ReviewTask)
        .filter(
            ReviewTask.tenant_id == user.tenant_id,
            ReviewTask.client_id == client_id,
            ReviewTask.status == "pending",
        )
        .count()
    )
    if start_date or end_date:
        date_range = f"{start_date or '最早'} ~ {end_date or '至今'}"
    elif period:
        date_range = period
    else:
        date_range = "全部日期"
    return SummaryOut(
        period=period,
        date_range=date_range,
        income=fmt(income),
        expense=fmt(expense),
        net=fmt(income - expense),
        review_count=review_count,
        by_category=[{"category": k, "amount": fmt(v)} for k, v in sorted(by_cat.items(), key=lambda x: -x[1])],
    )
