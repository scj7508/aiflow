from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import config, security
from ..database import get_db
from ..models import AuditLog, Category, Template, User
from ..schemas import CategoryCreate, CategoryOut
from ..utils.net import client_ip

router = APIRouter(prefix="/rules", tags=["rules"])

WRITE_ROLES = ("admin", "operator")


class TemplateOut(BaseModel):
    id: int
    name: str
    source_type: str
    format: str
    fingerprint: str | None = None
    header_map: dict | None = None
    sample_headers: list | None = None
    origin: str | None = None
    hit_count: int
    enabled: bool
    confirmed: bool

    class Config:
        from_attributes = True


class TemplateUpdate(BaseModel):
    header_map: dict | None = None
    enabled: bool | None = None
    confirmed: bool | None = None


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    return db.query(Category).filter(Category.tenant_id == user.tenant_id).all()


@router.post("/categories", response_model=CategoryOut)
def create_category(
    payload: CategoryCreate,
    request: Request,
    user: User = Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    rule = Category(
        tenant_id=user.tenant_id,
        keywords=payload.keywords,
        category=payload.category,
        priority=payload.priority,
        match_scope=payload.match_scope if payload.match_scope in ("summary", "counterparty", "both") else "summary",
    )
    db.add(rule)
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            action="category_created",
            target=f"category:{rule.category}",
            detail=f"关键词：{payload.keywords}",
            ip=client_ip(request),
        )
    )
    db.commit()
    db.refresh(rule)
    return rule


@router.get("/templates", response_model=list[TemplateOut])
def list_templates(
    user=Depends(security.require_role()),
    db: Session = Depends(get_db),
):
    return (
        db.query(Template)
        .filter(Template.tenant_id == user.tenant_id)
        .order_by(Template.id.desc())
        .all()
    )


@router.patch("/templates/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: int,
    payload: TemplateUpdate,
    request: Request,
    user: User = Depends(security.require_role(*WRITE_ROLES)),
    db: Session = Depends(get_db),
):
    template = (
        db.query(Template)
        .filter(Template.id == template_id, Template.tenant_id == user.tenant_id)
        .first()
    )
    if template is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    if payload.header_map is not None:
        template.header_map = payload.header_map
    if payload.enabled is not None:
        template.enabled = payload.enabled
    if payload.confirmed is not None:
        template.confirmed = payload.confirmed
    db.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            action="template_updated",
            target=f"template:{template_id}",
            detail="人工调整列映射或启停状态",
            ip=client_ip(request),
        )
    )
    db.commit()
    db.refresh(template)
    return template


@router.get("/llm-status")
def llm_status(user=Depends(security.require_role())):
    """返回本地模型配置（不含密钥，纯内网地址）。"""
    return {
        "enabled": config.LLM_ENABLED,
        "base_url": config.LLM_BASE_URL,
        "model": config.LLM_MODEL,
        "deployment": "local_ollama",
        "external_access": False,
    }
