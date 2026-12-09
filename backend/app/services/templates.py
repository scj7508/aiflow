"""模板指纹服务：表头归一化 → 指纹 → 查找/保存/命中统计。"""
import hashlib
import re
from difflib import SequenceMatcher

from sqlalchemy.orm import Session

from ..config import TEMPLATE_SIMILARITY
from ..models import AuditLog, Template
from ..security import utcnow


def normalize_header(text: str) -> str:
    """归一化表头：去空白标点、全角转半角、统一大小写，保留中文与字母数字。"""
    normalized = []
    for ch in str(text or ""):
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        if ch.isalnum() or "\u4e00" <= ch <= "\u9fff":
            normalized.append(ch.lower())
    return "".join(normalized)


def compute_fingerprint(headers: list[str]) -> str:
    """对表头序列生成稳定指纹。列顺序不同视为不同模板。"""
    joined = "|".join(normalize_header(h) for h in headers if normalize_header(h))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def header_similarity(a: list[str], b: list[str]) -> float:
    """表头序列相似度，用于指纹未精确命中时的兜底。"""
    sa = "|".join(normalize_header(h) for h in a)
    sb = "|".join(normalize_header(h) for h in b)
    if not sa or not sb:
        return 0.0
    return SequenceMatcher(None, sa, sb).ratio()


def find_template(
    db: Session, tenant_id: int, source_type: str, fingerprint: str, headers: list[str]
) -> Template | None:
    """先按指纹精确命中；未命中再在同源启用模板中找相似表头。"""
    exact = (
        db.query(Template)
        .filter(
            Template.tenant_id == tenant_id,
            Template.source_type == source_type,
            Template.fingerprint == fingerprint,
            Template.enabled.is_(True),
            Template.confirmed.is_(True),
        )
        .first()
    )
    if exact is not None:
        return exact

    candidates = (
        db.query(Template)
        .filter(
            Template.tenant_id == tenant_id,
            Template.source_type == source_type,
            Template.enabled.is_(True),
            Template.confirmed.is_(True),
        )
        .all()
    )
    best, best_score = None, 0.0
    for template in candidates:
        sample = template.sample_headers or []
        score = header_similarity(headers, sample)
        if score > best_score:
            best, best_score = template, score
    return best if best_score >= TEMPLATE_SIMILARITY else None


def save_template(
    db: Session,
    tenant_id: int,
    source_type: str,
    name: str,
    fingerprint: str,
    headers: list[str],
    header_map: dict,
    origin: str = "keyword",
    confirmed: bool = False,
    format: str = "xlsx",
) -> Template:
    template = Template(
        tenant_id=tenant_id,
        name=name,
        source_type=source_type,
        format=format,
        fingerprint=fingerprint,
        header_map=header_map,
        sample_headers=headers,
        origin=origin,
        confirmed=confirmed,
        enabled=True,
        hit_count=0,
    )
    db.add(template)
    db.flush()
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            action="template_created",
            target=f"template:{template.id}",
            detail=f"{source_type} · {name} · 来源 {origin} · {'已确认' if confirmed else '待确认'}",
        )
    )
    return template


def record_hit(db: Session, template: Template) -> None:
    template.hit_count = (template.hit_count or 0) + 1
    template.last_hit_at = utcnow()
    db.add(
        AuditLog(
            tenant_id=template.tenant_id,
            action="template_hit",
            target=f"template:{template.id}",
            detail=f"{template.name} 命中，累计 {template.hit_count} 次",
        )
    )
