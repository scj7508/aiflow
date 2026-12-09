"""上传文件硬校验：大小上限 + 魔数，防止伪装扩展名与内存打爆。"""
from pathlib import Path

from .. import config

PDF_MAGIC = b"%PDF-"
XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
UTF8_BOM = b"\xef\xbb\xbf"
UTF16_LE_BOM = b"\xff\xfe"
UTF16_BE_BOM = b"\xfe\xff"


def validate_upload(original_name: str, content: bytes) -> None:
    """不合法直接抛 ValueError，由路由层转 400。"""
    if not content:
        raise ValueError("文件为空")
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise ValueError(
            f"文件超过 {config.MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限"
        )

    suffix = Path(original_name or "").suffix.lower()
    if suffix == ".pdf" and not content[:5].startswith(PDF_MAGIC):
        raise ValueError("PDF 文件头不合法（可能只是改了扩展名）")
    if suffix == ".xlsx" and not content[:4].startswith(XLSX_MAGIC):
        raise ValueError("Excel 文件头不合法（可能只是改了扩展名）")
    if suffix == ".xls" and not content[:8].startswith(XLS_MAGIC):
        raise ValueError("旧版 Excel 文件头不合法")
    if suffix in (".csv", ".txt"):
        head = content[:1024]
        has_bom = head.startswith((UTF8_BOM, UTF16_LE_BOM, UTF16_BE_BOM))
        # UTF-16 BOM 的文本含大量 NUL 属正常；除此之外前 1KB 大量 NUL 视为二进制
        if not has_bom and head[:512].count(b"\x00") > 16:
            raise ValueError("文本文件包含大量二进制字节，拒绝解析")
