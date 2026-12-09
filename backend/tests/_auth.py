"""测试脚本共享鉴权助手：为指定租户确保 admin 用户存在并登录取 JWT。

脚本在 api 容器内运行（cwd=/app）。直接写库建号，避免依赖种子账号的
强制改密状态；随后走 /auth/login 获取 token，用于 token 鉴权改造后的接口。
"""
import sys

sys.path.insert(0, "/app")

from sqlalchemy import text  # noqa: E402

from backend.app.database import engine  # noqa: E402

BASE = "http://127.0.0.1:8017"


def ensure_admin_token(tenant_id: int, username: str, password: str) -> dict:
    """确保租户内存在可用 admin（不存在则建、存在则重置），返回鉴权请求头。"""
    from backend.app import security

    pwd_hash = security.hash_password(password)
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT id FROM users WHERE username = :u"), {"u": username}
        ).fetchone()
        if row is None:
            conn.execute(
                text(
                    "INSERT INTO users (tenant_id, username, password_hash, display_name,"
                    " role, status, must_change_password, failed_attempts)"
                    " VALUES (:t, :u, :p, '验证脚本', 'admin', 'active', :flag, 0)"
                ),
                {"t": tenant_id, "u": username, "p": pwd_hash, "flag": False},
            )
        else:
            conn.execute(
                text(
                    "UPDATE users SET password_hash = :p, tenant_id = :t, role = 'admin',"
                    " status = 'active', must_change_password = :flag, failed_attempts = 0,"
                    " locked_until = NULL WHERE username = :u"
                ),
                {"p": pwd_hash, "t": tenant_id, "u": username, "flag": False},
            )

    import httpx

    r = httpx.post(
        BASE + "/api/v1/auth/login",
        json={"username": username, "password": password},
        timeout=30,
    )
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["token"]}
