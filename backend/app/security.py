"""认证核心：密码哈希（bcrypt）、JWT 签发/校验、当前用户依赖。

安全底线：
- 身份只来自登录态，任何接口不信任请求头声明的租户；
- 停用成员后 token 立即失效（每次请求都查库校验 status）；
- 强制改密未完成时，除改密/自身信息外的接口一律 403。
"""

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from . import config
from .database import get_db
from .models import User

_bearer = HTTPBearer(auto_error=False)

ROLES = ("admin", "operator", "viewer")


def utcnow() -> datetime:
    """统一用 naive UTC 写入 TIMESTAMP WITHOUT TIME ZONE；展示层再转东八区。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# 防用户名枚举：用户不存在时也做一次等价的 bcrypt 校验，抹平响应时间差
DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"aiflow-dummy-password", bcrypt.gensalt()).decode("utf-8")


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password_or_dummy(plain: str, hashed: str | None) -> bool:
    """用户存在与否都执行 bcrypt，避免计时侧信道推断用户名是否存在。"""
    return verify_password(plain, hashed or DUMMY_PASSWORD_HASH)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def validate_password_strength(pw: str) -> str | None:
    """返回中文错误提示；通过则返回 None。"""
    if len(pw) < 8:
        return "密码至少 8 位"
    if not any(c.isdigit() for c in pw) or not any(c.isalpha() for c in pw):
        return "密码必须同时包含字母和数字"
    return None


def create_token(user: User) -> str:
    """token_version 参与签名：改密/停用/降权后旧 token 立即失效。"""
    payload = {
        "tenant_id": user.tenant_id,
        "user_id": user.id,
        "ver": getattr(user, "token_version", 0),
        "exp": datetime.now(timezone.utc) + timedelta(hours=config.TOKEN_EXPIRE_HOURS),
    }
    return jwt.encode(payload, config.AUTH_SECRET, algorithm="HS256")


def bump_token_version(user: User) -> None:
    """使该用户已签发的所有 token 失效；调用方随后 commit。"""
    user.token_version = (getattr(user, "token_version", 0) or 0) + 1


def _load_user(credentials: HTTPAuthorizationCredentials | None, db: Session) -> User:
    if credentials is None or (credentials.scheme or "").lower() != "bearer":
        raise HTTPException(status_code=401, detail="未登录")
    try:
        payload = jwt.decode(credentials.credentials, config.AUTH_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    try:
        user_id = int(payload.get("user_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    # 改密/停用/降权后 token_version 递增，旧 token 立即作废
    try:
        token_ver = int(payload.get("ver", 0))
    except (TypeError, ValueError):
        token_ver = -1
    if token_ver != (getattr(user, "token_version", 0) or 0):
        raise HTTPException(status_code=401, detail="登录状态已变更，请重新登录")
    if user.status != "active":
        raise HTTPException(status_code=401, detail="账号已停用")
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    """基础鉴权依赖：只校验登录态（改密接口与 /auth/me 使用）。"""
    return _load_user(credentials, db)


def require_role(*roles: str):
    """业务接口依赖：校验角色，并拦截未完成强制改密的用户。"""

    def dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
        db: Session = Depends(get_db),
    ) -> User:
        user = _load_user(credentials, db)
        if user.must_change_password:
            raise HTTPException(
                status_code=403,
                detail={"code": "password_change_required", "message": "请先修改初始密码"},
            )
        if roles and user.role not in roles:
            raise HTTPException(status_code=403, detail="权限不足")
        return user

    return dependency
