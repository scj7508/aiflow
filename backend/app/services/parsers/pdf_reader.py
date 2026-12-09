"""PDF 表格读取：文本层用 pdfplumber，扫描件用本地 OCR。

输出统一的二维字符串行 + 行号到页码的映射，供 table_reader / 三级链路复用。
OCR 只在本机运行，不调用任何外部服务。
默认 Tesseract（chi_sim+eng），可选 PaddleOCR。
"""
from pathlib import Path

OCR_ENGINE = "tesseract"  # tesseract / paddleocr


def has_text_layer(path: Path) -> bool:
    """判断 PDF 是否有可用文本层（扫描件通常没有）。"""
    try:
        import fitz
        doc = fitz.open(path)
        try:
            chars = 0
            for page in doc:
                chars += len(page.get_text().strip())
                if chars > 50:
                    return True
            return False
        finally:
            doc.close()
    except Exception:
        return False


def _rows_from_cells(table: list[list]) -> list[list[str]]:
    rows = []
    for row in table:
        cells = ["" if c is None else str(c).strip() for c in row]
        if any(cells):
            rows.append(cells)
    return rows


def read_text_tables(path: Path) -> tuple[list[list[str]], dict[int, int]]:
    """用 pdfplumber 逐页抽取表格；无表格线时退回按文本行切分。"""
    import pdfplumber

    rows: list[list[str]] = []
    page_map: dict[int, int] = {}
    with pdfplumber.open(path) as pdf:
        for page_no, page in enumerate(pdf.pages, start=1):
            tables = page.extract_tables() or []
            page_rows: list[list[str]] = []
            for table in tables:
                page_rows.extend(_rows_from_cells(table))
            if not page_rows:
                # 无表格线：按文本行切分，用两个以上空格作为列分隔
                for line in (page.extract_text() or "").splitlines():
                    parts = [c.strip() for c in line.split("  ") if c.strip()]
                    if parts:
                        page_rows.append(parts)
            for row in page_rows:
                page_map[len(rows)] = page_no
                rows.append(row)
    return rows, page_map


def _group_lines_into_rows(lines: list[dict], y_tol: float = 6.0) -> list[list[dict]]:
    """按 y 坐标把 OCR 文本行聚成表格行。"""
    groups: list[list[dict]] = []
    for item in sorted(lines, key=lambda x: (x["y"], x["x"])):
        placed = False
        for group in groups:
            if abs(group[0]["y"] - item["y"]) <= y_tol:
                group.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])
    for group in groups:
        group.sort(key=lambda x: x["x"])
    return groups


def _ocr_page(image) -> list[dict]:
    """调用本地 PaddleOCR，返回带坐标的文本行。模型按需加载并缓存。"""
    global _OCR
    if _OCR is None:
        from paddleocr import PaddleOCR
        _OCR = PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
    result = _OCR.predict(image)
    lines: list[dict] = []
    for res in result or []:
        data = dict(res) if not isinstance(res, dict) else res
        texts = data.get("rec_texts") or []
        scores = data.get("rec_scores") or []
        polys = data.get("dt_polys") or []
        for i, text in enumerate(texts):
            box = polys[i] if i < len(polys) else None
            if box is None or len(box) == 0:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            lines.append({
                "text": str(text).strip(),
                "score": float(scores[i]) if i < len(scores) else 0.0,
                "x": min(xs),
                "y": sum(ys) / len(ys),
            })
    return lines


_OCR = None


def _ocr_tesseract_rows(image) -> list[list[str]]:
    """系统 Tesseract（chi_sim+eng）按行识别，行内按多空格切列。

    实测对规整表格效果优于 TSV 模式（TSV 会把中文拆成单字）。
    """
    import io
    import re
    import subprocess

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "6"],
        input=buf.getvalue(), capture_output=True, timeout=120,
    )
    if proc.returncode != 0:
        return []
    rows: list[list[str]] = []
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        # 两个及以上空格视为列分隔；同时兼容 OCR 把千分位识别成 "12, 800.00"
        parts = [re.sub(r",\s+", ",", p.strip()) for p in re.split(r"\s{2,}", line) if p.strip()]
        if parts:
            rows.append(parts)
    return rows


def read_scanned_tables_tesseract(path: Path) -> tuple[list[list[str]], dict[int, int]]:
    """Tesseract 扫描件路径：逐页渲染 → 行级 OCR → 多空格切列。"""
    import fitz
    from PIL import Image
    import io

    rows: list[list[str]] = []
    page_map: dict[int, int] = {}
    doc = fitz.open(path)
    try:
        for page_no, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=fitz.Matrix(3, 3))
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            for row in _ocr_tesseract_rows(img):
                page_map[len(rows)] = page_no
                rows.append(row)
    finally:
        doc.close()
    return rows, page_map


def read_scanned_tables(path: Path) -> tuple[list[list[str]], dict[int, int]]:
    """扫描件：PyMuPDF 渲染成图片 → 本地 OCR → 按坐标重组表格行。"""
    import fitz

    rows: list[list[str]] = []
    page_map: dict[int, int] = {}
    doc = fitz.open(path)
    try:
        for page_no, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            image = pix.tobytes("png")
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(image))
            lines = _ocr_page(img)
            for group in _group_lines_into_rows(lines):
                cells = [item["text"] for item in group]
                if any(cells):
                    page_map[len(rows)] = page_no
                    rows.append(cells)
    finally:
        doc.close()
    return rows, page_map


def read_pdf_tables(path: Path) -> tuple[list[list[str]], dict[int, int]]:
    """自动选择文本层或 OCR 路径，返回 (表格行, 行号→页码)。

    扫描件默认用系统 Tesseract（chi_sim+eng 已内置，稳定且无需下载模型）；
    如需 PaddleOCR，把 OCR_ENGINE 设为 "paddleocr"（需装全 paddlex[ocr] 依赖）。
    """
    if has_text_layer(path):
        return read_text_tables(path)
    if OCR_ENGINE == "paddleocr":
        try:
            return read_scanned_tables(path)
        except Exception:
            pass
    return read_scanned_tables_tesseract(path)
