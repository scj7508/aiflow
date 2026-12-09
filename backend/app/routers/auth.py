"""登录认证：login / me / password。

登录失败计数与锁定、强制改密标记、审计日志都在这里处理。
"""

import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import config, security
from ..database import get_db
from ..models import AuditLog, Tenant, User
from ..schemas import LoginOut, LoginRequest, PasswordChange, UserOut
from ..utils.net import client_ip

router = APIRouter(prefix="/auth", tags=["auth"])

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


@router.post("/login", response_model=LoginOut)
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    now = security.utcnow()
    ip = client_ip(request)
    user = db.query(User).filter(User.username == body.username).first()

    if user is not None and user.locked_until and user.locked_until > now:
        mins = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise HTTPException(status_code=423, detail=f"账号已锁定，请约 {mins} 分钟后再试")

    # 用户不存在也做一次 bcrypt，抹平计时差异防用户名枚举
    ok = security.verify_password_or_dummy(
        body.password, user.password_hash if user is not None else None
    )
    if not ok:
        if user is not None:
            user.failed_attempts += 1
            detail = f"密码错误（连续第 {user.failed_attempts} 次）"
            if user.failed_attempts >= config.LOGIN_MAX_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=config.LOGIN_LOCK_MINUTES)
                user.failed_attempts = 0
                detail = f"密码错误次数达上限，锁定 {config.LOGIN_LOCK_MINUTES} 分钟"
            _audit(db, user.tenant_id, user.id, "login_failed", f"user:{user.id}", detail, ip)
        db.commit()
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    _audit(db, user.tenant_id, user.id, "login", f"user:{user.id}", "登录成功", ip)
    db.commit()
    return LoginOut(
        token=security.create_token(user),
        must_change_password=bool(user.must_change_password),
        user=UserOut.model_validate(user),
    )


@router.get("/me")
def me(user: User = Depends(security.get_current_user), db: Session = Depends(get_db)):
    tenant = db.get(Tenant, user.tenant_id)
    return {
        "user": UserOut.model_validate(user).model_dump(),
        "tenant": {"id": tenant.id, "name": tenant.name} if tenant else None,
    }


@router.put("/password")
def change_password(
    body: PasswordChange,
    request: Request,
    user: User = Depends(security.get_current_user),
    db: Session = Depends(get_db),
):
    if not security.verify_password(body.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    err = security.validate_password_strength(body.new_password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    user.password_hash = security.hash_password(body.new_password)
    user.must_change_password = False
    security.bump_token_version(user)  # 旧 token 立即失效，必须重新登录
    _audit(
        db, user.tenant_id, user.id, "password_change", f"user:{user.id}",
        "修改密码", client_ip(request),
    )
    db.commit()
    return {"ok": True}
