"""客户银行/支付账户台账：登记客户的多账户与期初余额。

余额校验策略：账户登记了 opening_balance 时可做「期初 + 逐笔 = 期末」全量校验；
未登记时退化为逐行连续性校验（不破坏既有回归）。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..models import AuditLog, BankAccount, Client, User
from ..schemas import BankAccountCreate, BankAccountOut, BankAccountPatch
from ..utils.money import parse_amount
from ..utils.net import client_ip

router = APIRouter(prefix="/clients/{client_id}/accounts", tags=["bank-accounts"])

KINDS = ("bank", "alipay", "wechat")


def _audit(db: Session, tenant_id: int, user_id, action: str, target: str, detail: str, ip: str):
    db.add(
        AuditLog(tenant_id=tenant_id, user_id=user_id, action=action, target=target, detail=detail, ip=ip)
    )


def _owned_client(db: Session, tenant_id: int, client_id: int) -> Client:
    row = db.query(Client).filter(Client.id == client_id, Client.tenant_id == tenant_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="客户不存在")
    return row


def _get_account(db: Session, tenant_id: int, client_id: int, account_id: int) -> BankAccount:
    row = (
        db.query(BankAccount)
        .filter(
            BankAccount.id == account_id,
            BankAccount.tenant_id == tenant_id,
            BankAccount.client_id == client_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    return row


def _validate_kind(kind: str | None) -> str | None:
    if kind is None:
        return None
    if kind not in KINDS:
        raise HTTPException(status_code=422, detail="账户类型必须是 bank / alipay / wechat 之一")
    return kind


def _parse_opening(value: str | None):
    if value is None:
        return None
    try:
        return parse_amount(value)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="期初余额格式不正确") from exc


@router.get("", response_model=list[BankAccountOut])
def list_accounts(
    client_id: int,
    user: User = Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    _owned_client(db, user.tenant_id, client_id)
    rows = (
        db.query(BankAccount)
        .filter(BankAccount.tenant_id == user.tenant_id, BankAccount.client_id == client_id)
        .order_by(BankAccount.id)
        .all()
    )
    return [
        BankAccountOut(
            id=r.id,
            client_id=r.client_id,
            kind=r.kind,
            bank_name=r.bank_name,
            account_no=r.account_no,
            account_name=r.account_name,
            currency=r.currency,
            opening_balance=fmt_opening(r.opening_balance),
            opening_date=r.opening_date,
            status=r.status,
            remark=r.remark,
            created_at=r.created_at,
        )
        for r in rows
    ]


def fmt_opening(value):
    return str(value) if value is not None else None


@router.post("", response_model=BankAccountOut, status_code=201)
def create_account(
    client_id: int,
    body: BankAccountCreate,
    request: Request,
    user: User = Depends(security.require_role("admin", "operator")),
    db: Session = Depends(get_db),
):
    client = _owned_client(db, user.tenant_id, client_id)
    kind = _validate_kind(body.kind)
    opening = _parse_opening(body.opening_balance)
    row = BankAccount(
        tenant_id=user.tenant_id,
        client_id=client.id,
        kind=kind,
        bank_name=body.bank_name,
        account_no=body.account_no,
        account_name=body.account_name,
        currency=body.currency or "CNY",
        opening_balance=opening,
        opening_date=body.opening_date,
        remark=body.remark,
    )
    db.add(row)
    db.flush()
    _audit(
        db, user.tenant_id, user.id, "account_create", f"account:{row.id}",
        f"客户 {client.name} 新增账户（{kind}）", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return BankAccountOut(
        id=row.id,
        client_id=row.client_id,
        kind=row.kind,
        bank_name=row.bank_name,
        account_no=row.account_no,
        account_name=row.account_name,
        currency=row.currency,
        opening_balance=fmt_opening(row.opening_balance),
        opening_date=row.opening_date,
        status=row.status,
        remark=row.remark,
        created_at=row.created_at,
    )


@router.patch("/{account_id}", response_model=BankAccountOut)
def patch_account(
    client_id: int,
    account_id: int,
    body: BankAccountPatch,
    request: Request,
    user: User = Depends(security.require_role("admin", "operator")),
    db: Session = Depends(get_db),
):
    client = _owned_client(db, user.tenant_id, client_id)
    row = _get_account(db, user.tenant_id, client_id, account_id)

    changes: list[str] = []
    kind = _validate_kind(body.kind)
    if kind is not None and row.kind != kind:
        row.kind = kind
        changes.append("类型")
    for field in ("bank_name", "account_no", "account_name", "currency", "remark"):
        value = getattr(body, field)
        if value is not None and getattr(row, field) != value:
            setattr(row, field, value)
            changes.append(field)
    if body.opening_balance is not None:
        opening = _parse_opening(body.opening_balance)
        if row.opening_balance != opening:
            row.opening_balance = opening
            changes.append("期初余额")
    if body.opening_date is not None and row.opening_date != body.opening_date:
        row.opening_date = body.opening_date
        changes.append("期初日期")
    if body.status is not None:
        if body.status not in ("active", "disabled"):
            raise HTTPException(status_code=422, detail="状态只能是 active / disabled")
        if row.status != body.status:
            row.status = body.status
            changes.append("状态")

    if not changes:
        raise HTTPException(status_code=400, detail="没有需要变更的字段")

    _audit(
        db, user.tenant_id, user.id, "account_update", f"account:{row.id}",
        f"客户 {client.name} 账户变更：{'、'.join(changes)}", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return BankAccountOut(
        id=row.id,
        client_id=row.client_id,
        kind=row.kind,
        bank_name=row.bank_name,
        account_no=row.account_no,
        account_name=row.account_name,
        currency=row.currency,
        opening_balance=fmt_opening(row.opening_balance),
        opening_date=row.opening_date,
        status=row.status,
        remark=row.remark,
        created_at=row.created_at,
    )
