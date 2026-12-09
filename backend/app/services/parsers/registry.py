from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from ... import config
from ...models import Template
from ..templates import compute_fingerprint, find_template, record_hit, save_template
from .alipay_csv import AlipayCsvExtractor
from .bank_excel import BankExcelExtractor
from .bank_pdf import BankPdfExtractor
from .base import Extractor, RawTransaction
from .llm_extractor import LlmExtractor
from .table_reader import (
    extract_by_map,
    find_header_row,
    is_map_valid,
    read_table,
    resolve_header_map,
)
from .wechat_csv import WechatCsvExtractor

EXTRACTORS: list[Extractor] = [
    AlipayCsvExtractor(),
    WechatCsvExtractor(),
    BankExcelExtractor(),
    BankPdfExtractor(),
]


def get_extractor(source_type: str) -> Extractor:
    for extractor in EXTRACTORS:
        if extractor.supports(source_type):
            return extractor
    raise ValueError(f"不支持的来源类型: {source_type}")


@dataclass
class ExtractionResult:
    rows: list[RawTransaction] = field(default_factory=list)
    extractor: str = "keyword"          # keyword / template / llm
    template: Template | None = None
    mapping: dict | None = None
    headers: list[str] = field(default_factory=list)
    fingerprint: str = ""
    candidate: bool = False             # LLM 产出，需人工确认后才能沉淀为模板


def extract(path: Path, source_type: str) -> list[RawTransaction]:
    """兼容旧调用：仅返回交易行。"""
    extractor = get_extractor(source_type)
    rows = extractor.extract(path)
    if not rows and config.LLM_ENABLED:
        rows = LlmExtractor().extract(path)
    return rows


def extract_with_chain(
    path: Path,
    source_type: str,
    db: Session | None = None,
    tenant_id: int | None = None,
) -> ExtractionResult:
    """三级抽取：模板指纹 → 规则关键词 → 本地 LLM 冷启动。"""
    rows_table = read_table(path)
    header_idx, headers = find_header_row(rows_table)
    fingerprint = compute_fingerprint(headers)

    # PDF 场景记录 行号→页码，供溯源回填
    page_map: dict[int, int] = {}
    if path.suffix.lower() == ".pdf":
        from .pdf_reader import read_pdf_tables
        _, page_map = read_pdf_tables(path)

    def with_pages(rows: list[RawTransaction]) -> list[RawTransaction]:
        if page_map:
            for row in rows:
                # extract_by_map 的 source_row 比表格数组索引大 1
                idx = (row.source_row or 1) - 1
                row.source_page = page_map.get(idx) or page_map.get(row.source_row or 0)
        return rows

    # ① 模板命中：直接用已确认的列映射，最快且最稳
    if db is not None and tenant_id is not None:
        template = find_template(db, tenant_id, source_type, fingerprint, headers)
        if template is not None:
            mapping = dict(template.header_map or {})
            # 旧模板缺新增字段（order_no/pay_method 等）时，用规则关键词补齐缺失字段；
            # 不覆盖模板已有的映射，也不重复占用模板已使用的列
            used_cols = {v for v in mapping.values() if v is not None}
            for field_name, idx in resolve_header_map(headers).items():
                if mapping.get(field_name) is None and idx is not None and idx not in used_cols:
                    mapping[field_name] = idx
            try:
                rows = with_pages(extract_by_map(rows_table, header_idx, mapping, source_type))
            except (ValueError, KeyError, TypeError, IndexError):
                rows = []
            # 模板误命中（旧映射对不上当前列）时抽不到任何行：不记录命中，降级到规则层重解析
            if rows:
                record_hit(db, template)
                return ExtractionResult(
                    rows=rows, extractor="template", template=template,
                    mapping=mapping, headers=headers, fingerprint=fingerprint,
                )

    # ② 规则关键词：各来源专用解析器，命中后沉淀为已确认模板
    try:
        rule_rows = get_extractor(source_type).extract(path)
    except (ValueError, KeyError):
        rule_rows = []
    if rule_rows:
        mapping = resolve_header_map(headers)
        template = None
        if db is not None and tenant_id is not None and is_map_valid(mapping):
            template = save_template(
                db, tenant_id, source_type,
                name=f"{source_type} 表头模板",
                fingerprint=fingerprint, headers=headers,
                header_map=mapping, origin="keyword", confirmed=True,
                format=path.suffix.lower().lstrip("."),
            )
        return ExtractionResult(
            rows=with_pages(rule_rows), extractor="keyword", template=template,
            mapping=mapping, headers=headers, fingerprint=fingerprint,
        )

    # ③ 本地 LLM 冷启动：只出映射，产出候选模板待人工确认
    if config.LLM_ENABLED:
        try:
            mapping = LlmExtractor().propose_mapping(headers, rows_table[header_idx + 1 :])
            rows = with_pages(extract_by_map(rows_table, header_idx, mapping, source_type))
            return ExtractionResult(
                rows=rows, extractor="llm", mapping=mapping,
                headers=headers, fingerprint=fingerprint, candidate=True,
            )
        except Exception:
            # 模型不可用或输出无效时降级为空结果，由上层标记待复核
            return ExtractionResult(
                extractor="llm", headers=headers, fingerprint=fingerprint,
            )

    return ExtractionResult(headers=headers, fingerprint=fingerprint)


def detect_source_type(path: Path, original_name: str | None = None) -> str:
    """基于原始文件名和解码后的表头特征判断来源类型，不能依赖存储后的 UUID 文件名。"""
    from ...utils.encoding import detect_encoding

    name = (original_name or path.name).lower()
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xls"):
        return "bank_excel"
    if suffix == ".csv" or suffix == ".txt":
        if "微信" in name or "wechat" in name:
            return "wechat_csv"
        if "支付宝" in name or "alipay" in name:
            return "alipay_csv"
        # 文件名只作第一信号；改名后靠表头关键词加权判断，避免一律当支付宝
        text = path.read_text(encoding=detect_encoding(path), errors="replace")[:4096]
        wechat_hits = sum(
            1 for k in ("商户单号", "当前状态", "支付方式", "交易类型", "交易对方") if k in text
        )
        alipay_hits = sum(
            1 for k in ("交易分类", "商品说明", "收/付款方式", "交易号", "资金状态") if k in text
        )
        if wechat_hits > alipay_hits:
            return "wechat_csv"
        if alipay_hits > wechat_hits:
            return "alipay_csv"
        return "wechat_csv" if any(k in name for k in ("微信", "wechat")) else "alipay_csv"
    if suffix == ".pdf":
        return "bank_pdf"
    raise ValueError(f"不支持的文件格式: {suffix}")
