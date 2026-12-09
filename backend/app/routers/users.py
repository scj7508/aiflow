"""成员管理（admin 专属）：列表 / 新增 / 改角色、停用启用、重置密码。

服务端强制两条底线：
- 不能停用自己的账号；
- 最后一个可用 admin 不可被降级或停用。
停用后 token 由 get_current_user 的 status 校验立即失效。
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import security
from ..database import get_db
from ..models import AuditLog, User
from ..schemas import UserCreate, UserList, UserOut, UserPatch
from ..utils.net import client_ip

router = APIRouter(prefix="/users", tags=["users"])

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")


def _audit(db: Session, tenant_id: int, user_id, action: str, target: str, detail: str, ip: str):
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            target=target,
            detail=detail,
            ip=ip,
        )
    )


def _other_active_admins(db: Session, tenant_id: int, exclude_user_id: int) -> int:
    return (
        db.query(User)
        .filter(
            User.tenant_id == tenant_id,
            User.role == "admin",
            User.status == "active",
            User.id != exclude_user_id,
        )
        .count()
    )


def _get_tenant_user(db: Session, tenant_id: int, user_id: int) -> User:
    row = db.query(User).filter(User.id == user_id, User.tenant_id == tenant_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="成员不存在")
    return row


@router.get("", response_model=UserList)
def list_users(
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    rows = db.query(User).filter(User.tenant_id == user.tenant_id).order_by(User.id).all()
    return UserList(items=[UserOut.model_validate(r) for r in rows])


@router.post("", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreate,
    request: Request,
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    if not USERNAME_RE.fullmatch(body.username):
        raise HTTPException(status_code=422, detail="用户名须为 3~32 位字母、数字或下划线")
    if db.query(User).filter(User.username == body.username).first() is not None:
        raise HTTPException(status_code=422, detail="用户名已存在")
    if body.role not in security.ROLES:
        raise HTTPException(status_code=422, detail="角色必须是 admin / operator / viewer 之一")
    err = security.validate_password_strength(body.password)
    if err:
        raise HTTPException(status_code=422, detail=err)

    new = User(
        tenant_id=user.tenant_id,
        username=body.username,
        password_hash=security.hash_password(body.password),
        display_name=(body.display_name or body.username)[:100],
        role=body.role,
        must_change_password=True,  # 首次登录强制改密
    )
    db.add(new)
    db.flush()
    _audit(
        db, user.tenant_id, user.id, "user_create", f"user:{new.id}",
        f"新增成员 {new.username}（{new.role}）", client_ip(request),
    )
    db.commit()
    db.refresh(new)
    return UserOut.model_validate(new)


@router.patch("/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    body: UserPatch,
    request: Request,
    user: User = Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    target = _get_tenant_user(db, user.tenant_id, user_id)
    ip = client_ip(request)
    changes: list[str] = []
    security_changed = False

    if body.role is not None and body.role != target.role:
        if body.role not in security.ROLES:
            raise HTTPException(status_code=422, detail="角色必须是 admin / operator / viewer 之一")
        if target.role == "admin" and _other_active_admins(db, user.tenant_id, target.id) == 0:
            raise HTTPException(status_code=400, detail="不能降级最后一个管理员")
        target.role = body.role
        changes.append(f"角色→{body.role}")
        security_changed = True

    if body.status is not None and body.status != target.status:
        if body.status not in ("active", "disabled"):
            raise HTTPException(status_code=422, detail="状态只能是 active / disabled")
        if target.id == user.id:
            raise HTTPException(status_code=400, detail="不能停用自己的账号")
        if (
            body.status == "disabled"
            and target.role == "admin"
            and _other_active_admins(db, user.tenant_id, target.id) == 0
        ):
            raise HTTPException(status_code=400, detail="不能停用最后一个管理员")
        target.status = body.status
        security_changed = True
        if body.status == "disabled":
            target.failed_attempts = 0
            target.locked_until = None
        changes.append(f"状态→{body.status}")

    if body.display_name is not None:
        target.display_name = body.display_name[:100]
        changes.append("姓名更新")

    if body.password:
        err = security.validate_password_strength(body.password)
        if err:
            raise HTTPException(status_code=422, detail=err)
        target.password_hash = security.hash_password(body.password)
        target.must_change_password = True  # 重置后强制改密
        target.failed_attempts = 0
        target.locked_until = None
        changes.append("密码重置")
        security_changed = True

    if not changes:
        raise HTTPException(status_code=400, detail="没有需要变更的字段")
    if security_changed:
        security.bump_token_version(target)  # 旧 token 全部作废

    _audit(
        db, user.tenant_id, user.id, "user_update", f"user:{target.id}",
        f"成员 {target.username}：{'、'.join(changes)}", ip,
    )
    db.commit()
    db.refresh(target)
    return UserOut.model_validate(target)
