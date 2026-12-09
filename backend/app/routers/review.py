from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..dependencies import get_owned_client
from ..models import AuditLog, ReviewTask, Template, Transaction, User
from ..schemas import ReviewOut, ReviewResolve
from ..services.parsers.table_reader import is_map_valid
from ..services.templates import compute_fingerprint, save_template
from ..utils.money import parse_amount
from ..utils.net import client_ip

router = APIRouter(prefix="/review-tasks", tags=["review"])

WRITE_ROLES = ("admin", "operator")


@router.get("", response_model=list[ReviewOut])
def list_reviews(
    client_id: int,
    status: str = "pending",
    page: int = 1,
    size: int = 50,
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    page = max(1, page)
    size = max(1, min(size, 200))
    return (
        db.query(ReviewTask)
        .filter(
            ReviewTask.tenant_id == user.tenant_id,
            ReviewTask.client_id == client_id,
            ReviewTask.status == status,
        )
        .order_by(ReviewTask.id)
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )


@router.post("/{task_id}/resolve", response_model=ReviewOut)
def resolve_review(
    task_id: int,
    payload: ReviewResolve,
    request: Request,
    client_id: int,
    user: User = Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    task = (
        db.query(ReviewTask)
        .filter(
            ReviewTask.id == task_id,
            ReviewTask.tenant_id == user.tenant_id,
            ReviewTask.client_id == client_id,
        )
        .first()
    )
    if task is None:
        raise HTTPException(status_code=404, detail="复核任务不存在")

    # 纵深校验：即使 task 被污染，也只能改本租户本客户下的交易
    tx = None
    if task.transaction_id:
        tx = (
            db.query(Transaction)
            .filter(
                Transaction.id == task.transaction_id,
                Transaction.tenant_id == user.tenant_id,
                Transaction.client_id == client_id,
            )
            .first()
        )

    if tx is not None and payload.category:
        tx.category = payload.category
        tx.status = "confirmed"
        tx.confidence = 1.0
        tx.reviewed_by = user.id
        tx.reviewed_at = security.utcnow()

    if tx is not None and payload.amount:
        tx.amount = parse_amount(payload.amount)
        tx.reviewed_by = user.id
        tx.reviewed_at = security.utcnow()

    # 模板候选：人工确认后才沉淀为正式模板；拒绝则丢弃
    if task.issue_type == "template_pending" and task.payload:
        if payload.action == "confirm_template":
            mapping = payload.header_map or task.payload.get("header_map")
            headers = task.payload.get("headers") or []
            if not mapping or not is_map_valid(mapping):
                raise HTTPException(status_code=400, detail="列映射无效，无法确认模板")
            fingerprint = compute_fingerprint(headers)
            source_type = task.payload.get("source_type", "bank_excel")
            existing = db.query(Template).filter(
                Template.tenant_id == user.tenant_id,
                Template.source_type == source_type,
                Template.fingerprint == fingerprint,
            ).first()
            if existing is None:
                saved = save_template(
                    db, user.tenant_id,
                    source_type,
                    name="人工确认的版式模板",
                    fingerprint=fingerprint,
                    headers=headers,
                    header_map=mapping,
                    origin="manual",
                    confirmed=True,
                )
                task.template_id = saved.id
            else:
                existing.confirmed = True
                existing.enabled = True
                existing.header_map = mapping
                task.template_id = existing.id
        elif payload.action == "reject_template":
            # 不保存模板，仅关闭任务
            pass

    task.status = "resolved" if payload.action != "ignore" else "ignored"
    task.resolved_by = user.id
    task.resolved_at = security.utcnow()
    task.resolve_action = payload.action
    task.resolve_note = (payload.note or "")[:500]
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            action="resolve_review",
            target=f"review:{task_id}",
            detail=payload.note or payload.action,
            ip=client_ip(request),
        )
    )
    db.commit()
    db.refresh(task)
    return task
