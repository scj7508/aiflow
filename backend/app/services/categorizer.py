from decimal import Decimal

from sqlalchemy.orm import Session

from ..models import Category, Transaction
from ..utils.money import abs_amount


def classify(summary: str, counterparty: str, rules: list[Category]) -> tuple[str | None, Decimal]:
    """本地词典分类，返回 (科目, 置信度)。不使用外部模型。

    match_scope 决定关键词匹配范围：summary（默认，仅摘要）、
    counterparty（仅交易对方）、both（任一命中即算）。
    """
    best_category = None
    best_score = Decimal("0.000")

    for rule in rules:
        if not rule.enabled:
            continue
        scope = getattr(rule, "match_scope", None) or "summary"
        targets = {
            "summary": [summary or ""],
            "counterparty": [counterparty or ""],
            "both": [summary or "", counterparty or ""],
        }.get(scope, [summary or ""])
        for keyword in str(rule.keywords).split(","):
            kw = keyword.strip()
            if not kw:
                continue
            if any(kw in text for text in targets):
                score = Decimal("0.95") if rule.priority == "高" else Decimal("0.88")
                if rule.priority == "低":
                    score = Decimal("0.80")
                if score > best_score:
                    best_score = score
                    best_category = rule.category

    return best_category, best_score


def load_rules(db: Session, tenant_id: int) -> list[Category]:
    return db.query(Category).filter(Category.tenant_id == tenant_id, Category.enabled.is_(True)).all()


def apply_categories(db: Session, tenant_id: int, rows: list[Transaction]) -> int:
    """批量分类，低置信记录标记为待复核。返回进入复核的数量。"""
    rules = load_rules(db, tenant_id)
    from ..config import CATEGORY_THRESHOLD

    threshold = Decimal(str(CATEGORY_THRESHOLD))
    review_count = 0
    for tx in rows:
        category, score = classify(tx.summary, tx.counterparty, rules)
        tx.confidence = score
        if category and score >= threshold:
            tx.category = category
        else:
            tx.category = None
            tx.status = "review"
            review_count += 1
    return review_count
