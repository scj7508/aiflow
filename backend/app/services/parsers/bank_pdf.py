"""银行流水 PDF 解析器：文本层或 OCR 读表后按关键词映射抽取。

作为规则层（②）的入口；模板命中（①）与 LLM 冷启动（③）由 registry 编排，
共用同一套表格行，保证三级路径输出一致。
"""
from pathlib import Path
from typing import List

from .base import Extractor, RawTransaction
from .pdf_reader import read_pdf_tables
from .table_reader import extract_by_map, find_header_row, is_map_valid, resolve_header_map


class BankPdfExtractor(Extractor):
    source_type = "bank_pdf"

    def extract(self, path: Path) -> List[RawTransaction]:
        rows, page_map = read_pdf_tables(path)
        if not rows:
            return []
        header_idx, _ = find_header_row(rows)
        mapping = resolve_header_map(rows[header_idx])
        if not is_map_valid(mapping):
            return []

        # extract_by_map 用逐行 offset 做 source_row；这里补上 PDF 页码
        result = extract_by_map(rows, header_idx, mapping, self.source_type)
        for row in result:
            idx = (row.source_row or 1) - 1
            row.source_page = page_map.get(idx) or page_map.get(row.source_row or 0)
        return result
