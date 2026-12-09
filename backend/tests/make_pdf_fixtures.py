"""生成 PDF 测试样例：文本型（带文本层）与扫描件（无文本层图片）。"""
from pathlib import Path

import fitz

FX = Path(__file__).resolve().parent / "fixtures"

HEADERS = ["交易日期", "摘要", "对方户名", "收/支", "交易金额", "余额"]
ROWS = [
    ["2026-11-01", "项目服务费", "星辰科技有限公司", "收入", "12,800.00", "62800.00"],
    ["2026-11-03", "办公用品采购", "得力办公", "支出", "328.50", "62471.50"],
    ["2026-11-05", "差旅酒店", "携程旅行", "支出", "1,200.00", "61271.50"],
    ["2026-11-08", "咨询费回款", "远见咨询", "收入", "5,000.00", "66271.50"],
]


def make_text_pdf():
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    font = "china-s"  # PyMuPDF 内置中文字体
    page.insert_text((40, 50), "银行流水交易明细", fontname=font, fontsize=14)
    page.insert_text((40, 75), "账号 ****3821  期间 2026-11", fontname=font, fontsize=10)
    x0, y0 = 40, 110
    col_w = [110, 150, 190, 70, 110, 100]
    row_h = 28
    all_rows = [HEADERS] + ROWS
    for r, row in enumerate(all_rows):
        x = x0
        for c, cell in enumerate(row):
            page.draw_rect(fitz.Rect(x, y0 + r * row_h, x + col_w[c], y0 + (r + 1) * row_h),
                           color=(0.6, 0.6, 0.6), width=0.5)
            page.insert_text((x + 4, y0 + r * row_h + 18), cell, fontname=font, fontsize=9)
            x += col_w[c]
    out = FX / "bank_text.pdf"
    doc.save(out)
    doc.close()
    print("generated", out.name)


def make_scanned_pdf():
    """把文本型 PDF 栅格化成图片再嵌入新 PDF，模拟无文本层扫描件。"""
    src = fitz.open(FX / "bank_text.pdf")
    pix = src[0].get_pixmap(matrix=fitz.Matrix(1.6, 1.6))
    src.close()
    doc = fitz.open()
    page = doc.new_page(width=pix.width, height=pix.height)
    page.insert_image(page.rect, pixmap=pix)
    out = FX / "bank_scanned.pdf"
    doc.save(out)
    doc.close()
    print("generated", out.name)


if __name__ == "__main__":
    make_text_pdf()
    make_scanned_pdf()
