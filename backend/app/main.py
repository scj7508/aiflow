import os
import sys
from pathlib import Path

import logging

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

# 支持直接运行：python backend/app/main.py
if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from backend.app.database import check_db, init_db
    from backend.app.routers import (
        audit,
        auth,
        bank_accounts,
        clients,
        reports,
        review,
        rules,
        statements,
        transactions,
        users,
    )
    from backend.app import config
    from backend.app.services.seed import seed_defaults
else:
    from . import config
    from .database import check_db, init_db
    from .routers import (
        audit,
        auth,
        bank_accounts,
        clients,
        reports,
        review,
        rules,
        statements,
        transactions,
        users,
    )
    from .services.seed import seed_defaults

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("aiflow")

app = FastAPI(title="AIFLOW 流水解析", version="0.1.0")

# 同域反代不需要 CORS；仅在显式配置白名单时放行，杜绝 "*" + credentials
if config.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

app.include_router(audit.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.include_router(clients.router, prefix="/api/v1")
app.include_router(bank_accounts.router, prefix="/api/v1")
app.include_router(statements.router, prefix="/api/v1")
app.include_router(transactions.router, prefix="/api/v1")
app.include_router(review.router, prefix="/api/v1")
app.include_router(rules.router, prefix="/api/v1")
app.include_router(reports.router, prefix="/api/v1")


@app.on_event("startup")
def startup():
    init_db()
    seed_defaults()
    if config.DATABASE_URL.endswith(":aiflow@localhost") or "@aiflow:aiflow@" in config.DATABASE_URL:
        logger.warning("检测到默认数据库口令，生产部署必须通过 POSTGRES_PASSWORD 环境变量修改")
    if not config.CORS_ORIGINS:
        logger.info("CORS 未放行任何跨域来源（同域反代模式）")


@app.get("/health")
def health():
    """返回 503 让编排层能识别数据库断连，而不是假活。"""
    if not check_db():
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ok", "database": "ok"}


if __name__ == "__main__":
    import uvicorn

    # 容器内必须监听 0.0.0.0，才能被其他容器/端口映射访问；宿主机映射限定 127.0.0.1
    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8017")))
