"""审计日志（admin 只读）。

审计记录只在本机构内可见，操作人显示名由软引用 user_id 关联，
用户被删除/停用也不会影响历史记录的展示。
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..models import AuditLog, User

router = APIRouter(prefix="/audit-logs", tags=["audit"])

MAX_LIMIT = 200
CST = timezone(timedelta(hours=8))  # 中国标准时间（UTC+8）


def _to_cst_iso(value: datetime | None) -> str | None:
    """数据库存 UTC，对外统一输出带 +08:00 偏移的本地时间。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(CST).isoformat()


@router.get("")
def list_audit_logs(
    action: str | None = None,
    user_id: int | None = None,
    client_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    query = db.query(AuditLog).filter(AuditLog.tenant_id == user.tenant_id)
    if action:
        query = query.filter(AuditLog.action == action)
    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    if client_id is not None:
        query = query.filter(AuditLog.client_id == client_id)

    total = query.count()
    rows = (
        query.order_by(AuditLog.id.desc())
        .offset(max(0, offset))
        .limit(min(max(1, limit), MAX_LIMIT))
        .all()
    )
    ids = {r.user_id for r in rows if r.user_id is not None}
    names: dict[int, str] = {}
    if ids:
        for u in db.query(User).filter(User.id.in_(ids)).all():
            names[u.id] = u.display_name or u.username

    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "action": r.action,
                "target": r.target,
                "detail": r.detail,
                "user_id": r.user_id,
                "user_name": names.get(r.user_id, "系统"),
                "client_id": r.client_id,
                "ip": r.ip,
                "created_at": _to_cst_iso(r.created_at),
            }
            for r in rows
        ],
    }
