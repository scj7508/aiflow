import hashlib
import logging
import uuid
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Request,
    UploadFile,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config, security
from ..config import UPLOAD_DIR
from ..database import SessionLocal, get_db
from ..dependencies import get_owned_client
from ..models import AuditLog, BankAccount, ReviewTask, Statement, Transaction
from ..schemas import ProgressOut, ProgressStep, StatementOut
from ..services.ingest import process_statement
from ..services.parsers.registry import detect_source_type
from ..utils.fileguard import validate_upload
from ..utils.net import client_ip

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/statements", tags=["statements"])

WRITE_ROLES = ("admin", "operator")
MAX_LIST_SIZE = 200


def run_parse_task(statement_id: int) -> None:
    """后台解析：独立 session，避免请求结束关闭 session 导致写入失效。"""
    db = SessionLocal()
    try:
        statement = db.get(Statement, statement_id)
        if statement is None or statement.status != "pending":
            return
        process_statement(db, statement)
    except Exception as exc:  # 兜底：process_statement 内部已处理失败状态
        logger.exception("后台解析账单 %s 失败", statement_id)
        try:
            statement = db.get(Statement, statement_id)
            if statement is not None and statement.status != "done":
                statement.status = "failed"
                statement.error_message = str(exc)[:1000]
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


@router.post("", response_model=StatementOut)
async def upload_statement(
    file: UploadFile = File(...),
    client_id: int | None = None,
    account_id: int | None = None,
    request: Request = None,
    background_tasks: BackgroundTasks = None,
    user=Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    if client_id is None:
        raise HTTPException(status_code=422, detail="缺少 client_id 参数")
    client = get_owned_client(db, user.tenant_id, client_id)
    if client.status == "archived":
        raise HTTPException(status_code=400, detail="客户已归档，不能上传账单；请先恢复客户")

    account = None
    if account_id is not None:
        account = (
            db.query(BankAccount)
            .filter(
                BankAccount.id == account_id,
                BankAccount.tenant_id == user.tenant_id,
                BankAccount.client_id == client_id,
            )
            .first()
        )
        if account is None:
            raise HTTPException(status_code=404, detail="账户不存在")

    original_name = file.filename or "未命名文件"

    # 流式读取：超限时立即停止，不把大文件整体拉进内存
    content = b""
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        content += chunk
        if len(content) > config.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="文件超过上传大小上限")
    try:
        validate_upload(original_name, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 同客户同文件名不允许重复上传（失败记录允许重试）
    by_name = (
        db.query(Statement)
        .filter(
            Statement.tenant_id == user.tenant_id,
            Statement.client_id == client_id,
            Statement.original_name == original_name,
            Statement.status != "failed",
        )
        .first()
    )
    if by_name is not None:
        raise HTTPException(
            status_code=409,
            detail=f"该客户下已上传过同名文件「{original_name}」（账单 #{by_name.id}），请改名后上传或先删除原账单",
        )

    # 兜底：改名但内容完全相同同样拒绝（失败记录允许重试）
    file_hash = hashlib.sha256(content).hexdigest()
    by_hash = (
        db.query(Statement)
        .filter(
            Statement.tenant_id == user.tenant_id,
            Statement.client_id == client_id,
            Statement.file_hash == file_hash,
            Statement.status != "failed",
        )
        .first()
    )
    if by_hash is not None:
        raise HTTPException(
            status_code=409,
            detail=f"该文件内容已上传过（账单 #{by_hash.id} {by_hash.original_name}），避免重复入库",
        )

    suffix = Path(original_name).suffix.lower()
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    stored_path = UPLOAD_DIR / stored_name
    stored_path.write_bytes(content)

    try:
        source_type = detect_source_type(stored_path, original_name=original_name)
    except ValueError as exc:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    statement = Statement(
        tenant_id=user.tenant_id,
        client_id=client_id,
        account_id=account.id if account else None,
        source_type=source_type,
        original_name=original_name,
        stored_path=str(stored_path),
        file_hash=file_hash,
        file_size=len(content),
        status="pending",
    )
    db.add(statement)
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            client_id=client_id,
            action="upload_statement",
            target="statement:new",
            detail=f"上传 {original_name}（{len(content)} 字节），来源 {source_type}",
            ip=client_ip(request),
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        # 并发同名上传由唯一索引兜底，返回 409 而不是 500
        db.rollback()
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="该客户下已存在同名或同内容账单") from exc
    db.refresh(statement)

    # 后台解析：请求立即返回，前端轮询 progress；事件循环不被 OCR/LLM 阻塞
    if background_tasks is not None:
        background_tasks.add_task(run_parse_task, statement.id)
    else:
        # 非 HTTP 调用（如直接单测）走同步路径，保持兼容
        try:
            process_statement(db, statement)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"解析失败: {exc}") from exc
    return statement


@router.get("", response_model=list[StatementOut])
def list_statements(
    client_id: int,
    page: int = 1,
    size: int = 50,
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    size = max(1, min(size, MAX_LIST_SIZE))
    page = max(1, page)
    return (
        db.query(Statement)
        .filter(Statement.tenant_id == user.tenant_id, Statement.client_id == client_id)
        .order_by(Statement.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )


@router.get("/{statement_id}/progress", response_model=ProgressOut)
def get_progress(
    statement_id: int,
    client_id: int,
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    get_owned_client(db, user.tenant_id, client_id)
    statement = (
        db.query(Statement)
        .filter(
            Statement.id == statement_id,
            Statement.tenant_id == user.tenant_id,
            Statement.client_id == client_id,
        )
        .first()
    )
    if statement is None:
        raise HTTPException(status_code=404, detail="账单不存在")

    done = statement.status == "done"
    parsing = statement.status == "parsing"
    failed = statement.status == "failed"
    steps = [
        ProgressStep(name="预处理", status="done" if done or parsing or failed else "pending"),
        ProgressStep(
            name="字段抽取",
            status="done" if done else "failed" if failed else "running" if parsing else "pending",
        ),
        ProgressStep(name="一致性校验", status="done" if done else "pending"),
        ProgressStep(name="分类入库", status="done" if done else "pending"),
    ]
    return ProgressOut(
        id=statement.id,
        status=statement.status,
        steps=steps,
        row_count=statement.row_count or 0,
        review_count=statement.review_count or 0,
    )


@router.delete("/{statement_id}")
def delete_statement(
    statement_id: int,
    client_id: int,
    request: Request = None,
    user=Depends(security.require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理员删除账单及其交易/复核任务，并清理物理文件（完整审计留痕）。"""
    get_owned_client(db, user.tenant_id, client_id)
    statement = (
        db.query(Statement)
        .filter(
            Statement.id == statement_id,
            Statement.tenant_id == user.tenant_id,
            Statement.client_id == client_id,
        )
        .first()
    )
    if statement is None:
        raise HTTPException(status_code=404, detail="账单不存在")

    stored_path = statement.stored_path
    db.query(Transaction).filter(
        Transaction.tenant_id == user.tenant_id,
        Transaction.statement_id == statement.id,
    ).delete(synchronize_session=False)
    db.query(ReviewTask).filter(
        ReviewTask.tenant_id == user.tenant_id,
        ReviewTask.statement_id == statement.id,
    ).delete(synchronize_session=False)
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            client_id=client_id,
            action="delete_statement",
            target=f"statement:{statement.id}",
            detail=f"删除账单 {statement.original_name} 及其关联交易与复核任务",
            ip=client_ip(request),
        )
    )
    db.delete(statement)
    db.commit()
    if stored_path:
        Path(stored_path).unlink(missing_ok=True)
    return {"ok": True}
