"""客户管理：列表（含统计聚合）/ 详情 / 新建 / 编辑 / 归档恢复。

- 写操作 operator 以上；归档与恢复 admin 专属；
- 客户不存在或不属于当前租户一律 404（不泄露存在性）；
- 归档是软删除，历史台账与账单全部保留，归档后拒绝上传。
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..models import AuditLog, Client, ReviewTask, Statement, Transaction, User
from ..schemas import ClientCreate, ClientList, ClientOut, ClientPatch
from ..utils.net import client_ip

router = APIRouter(prefix="/clients", tags=["clients"])

TAX_NO_RE = re.compile(r"^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$|^\d{3,4}-\d{7,8}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

WRITE_ROLES = ("admin", "operator")


def _audit(db: Session, tenant_id: int, user_id, action: str, target: str, detail: str, ip: str):
    db.add(
        AuditLog(tenant_id=tenant_id, user_id=user_id, action=action, target=target, detail=detail, ip=ip)
    )


def _get_client(db: Session, tenant_id: int, client_id: int) -> Client:
    row = db.query(Client).filter(Client.id == client_id, Client.tenant_id == tenant_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="客户不存在")
    return row


def _validate_fields(
    *,
    name=None,
    tax_no=None,
    contact_phone=None,
    contact_email=None,
) -> dict:
    """字段格式校验，返回规整后的值；非法直接 422。"""
    errors = []
    clean: dict = {}
    if name is not None:
        name = name.strip()
        if not (1 <= len(name) <= 200):
            errors.append("企业名称须为 1~200 字符")
        clean["name"] = name
    if tax_no:
        tax_no = tax_no.strip().upper()
        if not TAX_NO_RE.fullmatch(tax_no):
            errors.append("统一社会信用代码须为 18 位（字母数字组合）")
        clean["tax_no"] = tax_no
    if contact_phone:
        if not PHONE_RE.fullmatch(contact_phone.strip()):
            errors.append("电话须为手机号或座机（如 0571-88888888）")
        clean["contact_phone"] = contact_phone.strip()
    if contact_email:
        if not EMAIL_RE.fullmatch(contact_email.strip()):
            errors.append("邮箱格式不正确")
        clean["contact_email"] = contact_email.strip()
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))
    return clean


def _check_unique(db: Session, tenant_id: int, name: str, tax_no: str | None, exclude_id: int | None):
    q = db.query(Client).filter(Client.tenant_id == tenant_id, Client.name == name)
    if exclude_id:
        q = q.filter(Client.id != exclude_id)
    if q.first() is not None:
        raise HTTPException(status_code=422, detail="企业名称已存在")
    if tax_no:
        q2 = db.query(Client).filter(Client.tenant_id == tenant_id, Client.tax_no == tax_no)
        if exclude_id:
            q2 = q2.filter(Client.id != exclude_id)
        if q2.first() is not None:
            raise HTTPException(status_code=422, detail="统一社会信用代码已存在")


def _stats_map(db: Session, tenant_id: int, client_ids: list[int]) -> dict[int, dict]:
    """一次聚合出 账单数/交易数/待复核数，避免每行 COUNT。"""
    result = {cid: {"statement_count": 0, "transaction_count": 0, "pending_review_count": 0} for cid in client_ids}
    if not client_ids:
        return result
    for cid, cnt in (
        db.query(Statement.client_id, func.count(Statement.id))
        .filter(Statement.tenant_id == tenant_id, Statement.client_id.in_(client_ids))
        .group_by(Statement.client_id)
        .all()
    ):
        result[cid]["statement_count"] = cnt
    for cid, cnt in (
        db.query(Transaction.client_id, func.count(Transaction.id))
        .filter(Transaction.tenant_id == tenant_id, Transaction.client_id.in_(client_ids))
        .group_by(Transaction.client_id)
        .all()
    ):
        result[cid]["transaction_count"] = cnt
    for cid, cnt in (
        db.query(ReviewTask.client_id, func.count(ReviewTask.id))
        .filter(
            ReviewTask.tenant_id == tenant_id,
            ReviewTask.client_id.in_(client_ids),
            ReviewTask.status == "pending",
        )
        .group_by(ReviewTask.client_id)
        .all()
    ):
        result[cid]["pending_review_count"] = cnt
    return result


def _to_out(row: Client, stats: dict) -> ClientOut:
    out = ClientOut.model_validate(row)
    out.statement_count = stats.get("statement_count", 0)
    out.transaction_count = stats.get("transaction_count", 0)
    out.pending_review_count = stats.get("pending_review_count", 0)
    return out


@router.get("", response_model=ClientList)
def list_clients(
    keyword: str | None = None,
    status: str = "active",          # active / archived / all
    page: int = 1,
    size: int = 20,
    user: User = Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    query = db.query(Client).filter(Client.tenant_id == user.tenant_id)
    if status in ("active", "archived"):
        query = query.filter(Client.status == status)
    if keyword:
        kw = f"%{keyword}%"
        query = query.filter(
            (Client.name.like(kw)) | (Client.tax_no.like(kw)) | (Client.contact_name.like(kw))
        )
    total = query.count()
    rows = (
        query.order_by(Client.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    stats = _stats_map(db, user.tenant_id, [r.id for r in rows])
    return ClientList(total=total, items=[_to_out(r, stats[r.id]) for r in rows])


@router.get("/{client_id}", response_model=ClientOut)
def get_client(
    client_id: int,
    user: User = Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    row = _get_client(db, user.tenant_id, client_id)
    stats = _stats_map(db, user.tenant_id, [row.id])
    return _to_out(row, stats[row.id])


@router.get("/{client_id}/recent-statements")
def recent_statements(
    client_id: int,
    user: User = Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    row = _get_client(db, user.tenant_id, client_id)
    rows = (
        db.query(Statement)
        .filter(Statement.tenant_id == user.tenant_id, Statement.client_id == row.id)
        .order_by(Statement.id.desc())
        .limit(5)
        .all()
    )
    return [
        {
            "id": s.id,
            "source_type": s.source_type,
            "original_name": s.original_name,
            "period": s.period,
            "status": s.status,
            "row_count": s.row_count or 0,
            "review_count": s.review_count or 0,
        }
        for s in rows
    ]


@router.post("", response_model=ClientOut, status_code=201)
def create_client(
    body: ClientCreate,
    request: Request,
    user: User = Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    clean = _validate_fields(
        name=body.name,
        tax_no=body.tax_no,
        contact_phone=body.contact_phone,
        contact_email=body.contact_email,
    )
    _check_unique(db, user.tenant_id, clean["name"], clean.get("tax_no"), None)
    row = Client(
        tenant_id=user.tenant_id,
        **clean,
        short_name=(body.short_name or "")[:100] or None,
        legal_person=body.legal_person,
        industry=body.industry,
        taxpayer_type=body.taxpayer_type,
        contact_name=body.contact_name,
        address=body.address,
        remark=body.remark,
        status="active",
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    _audit(
        db, user.tenant_id, user.id, "client_create", f"client:{row.id}",
        f"新建客户 {row.name}", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return _to_out(row, _stats_map(db, user.tenant_id, [row.id])[row.id])


@router.patch("/{client_id}", response_model=ClientOut)
def patch_client(
    client_id: int,
    body: ClientPatch,
    request: Request,
    user: User = Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    row = _get_client(db, user.tenant_id, client_id)
    if row.status == "archived":
        raise HTTPException(status_code=400, detail="已归档客户仅可恢复，不能编辑")

    clean = _validate_fields(
        name=body.name,
        tax_no=body.tax_no,
        contact_phone=body.contact_phone,
        contact_email=body.contact_email,
    )
    if "name" in clean or "tax_no" in clean:
        _check_unique(
            db, user.tenant_id,
            clean.get("name", row.name),
            clean.get("tax_no", row.tax_no),
            exclude_id=row.id,
        )

    changes: list[str] = []
    for field in (
        "name", "short_name", "tax_no", "legal_person", "industry", "taxpayer_type",
        "contact_name", "contact_phone", "contact_email", "address", "remark",
    ):
        value = clean.get(field, getattr(body, field))
        if value is not None and getattr(row, field) != value:
            setattr(row, field, value)
            changes.append(field)
    if not changes:
        raise HTTPException(status_code=400, detail="没有需要变更的字段")
    row.updated_at = security.utcnow()
    _audit(
        db, user.tenant_id, user.id, "client_update", f"client:{row.id}",
        f"编辑客户 {row.name}：{'、'.join(changes)}", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return _to_out(row, _stats_map(db, user.tenant_id, [row.id])[row.id])


@router.post("/{client_id}/archive", response_model=ClientOut)
def archive_client(
    client_id: int,
    request: Request,
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    row = _get_client(db, user.tenant_id, client_id)
    if row.status == "archived":
        raise HTTPException(status_code=400, detail="客户已归档")
    row.status = "archived"
    row.archived_at = security.utcnow()
    row.updated_at = row.archived_at
    _audit(
        db, user.tenant_id, user.id, "client_archive", f"client:{row.id}",
        f"归档客户 {row.name}", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return _to_out(row, _stats_map(db, user.tenant_id, [row.id])[row.id])


@router.post("/{client_id}/restore", response_model=ClientOut)
def restore_client(
    client_id: int,
    request: Request,
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    row = _get_client(db, user.tenant_id, client_id)
    if row.status != "archived":
        raise HTTPException(status_code=400, detail="客户未归档，无需恢复")
    row.status = "active"
    row.archived_at = None
    row.updated_at = security.utcnow()
    _audit(
        db, user.tenant_id, user.id, "client_restore", f"client:{row.id}",
        f"恢复客户 {row.name}", client_ip(request),
    )
    db.commit()
    db.refresh(row)
    return _to_out(row, _stats_map(db, user.tenant_id, [row.id])[row.id])
