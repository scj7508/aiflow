# AIFLOW API 镜像：Python 3.12 + 本地 OCR（Tesseract 中文）+ PDF 解析
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

# 可选 apt 镜像源：国内构建机用国内镜像加速；离线现场直接 docker load，不触发构建。
# 覆盖示例：docker compose build --build-arg APT_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/debian api
ARG APT_MIRROR="https://mirrors.aliyun.com/debian"
# pip 源同理：国内构建机走镜像，避免 files.pythonhosted.org 超时
ARG PIP_INDEX_URL="https://mirrors.aliyun.com/pypi/simple/"

# 系统依赖：Tesseract（含简体中文）+ PyMuPDF 渲染所需运行库。
# 不装 PaddleOCR（依赖链重且与 numpy 版本冲突）；扫描件默认走 Tesseract。
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i "s|http://deb.debian.org/debian|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      tesseract-ocr \
      tesseract-ocr-chi-sim \
      libgl1 \
      libglib2.0-0; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir \
      --index-url "${PIP_INDEX_URL}" \
      --timeout 120 --retries 5 \
      -r /app/requirements.txt

COPY backend /app/backend
RUN mkdir -p /app/backend/data/uploads

EXPOSE 8017

# 容器内监听 0.0.0.0，由 HOST/PORT 环境变量控制（见 config / main）
CMD ["python", "backend/app/main.py"]
