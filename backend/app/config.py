import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# 运行库统一为 PostgreSQL。默认地址供宿主机直连开发；容器内由 compose 注入
# postgresql+psycopg2://aiflow:<pwd>@postgres:5432/aiflow 覆盖。
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg2://aiflow:aiflow@localhost:5432/aiflow",
)

# 认证（JWT）
TOKEN_EXPIRE_HOURS = int(os.getenv("TOKEN_EXPIRE_HOURS", "12"))
LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))      # 连续失败锁定阈值
LOGIN_LOCK_MINUTES = int(os.getenv("LOGIN_LOCK_MINUTES", "10"))     # 锁定时长

# JWT 密钥：环境变量优先；否则首次启动自动生成并落盘（随数据卷持久化，重启不掉线）
_auth_secret_file = DATA_DIR / ".auth_secret"
AUTH_SECRET = os.getenv("AUTH_SECRET", "")
if not AUTH_SECRET:
    if _auth_secret_file.exists():
        AUTH_SECRET = _auth_secret_file.read_text(encoding="utf-8").strip()
    if not AUTH_SECRET:
        AUTH_SECRET = secrets.token_urlsafe(48)
        _auth_secret_file.write_text(AUTH_SECRET, encoding="utf-8")

# 本地 LLM 冷启动（Ollama，仅限本机/docker 内网，不访问公网）
# 独立部署：http://127.0.0.1:11434；docker compose：http://ollama:11434
LLM_ENABLED = os.getenv("LLM_ENABLED", "true").lower() in ("1", "true", "yes")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:3b")
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "120"))  # 秒；冷启动偶发调用，允许较慢
LLM_MAX_SAMPLE_ROWS = 5                              # 送模型的表头样本行数

# 表头指纹：相似度达到此值视为同一模板（指纹精确命中失败时的兜底匹配）
# 财务数据错比风险高于漏报，阈值从 0.90 收紧到 0.95；模板命中后仍过硬校验
TEMPLATE_SIMILARITY = float(os.getenv("TEMPLATE_SIMILARITY", "0.95"))

# 分类阈值，低于此值进入人工复核
CATEGORY_THRESHOLD = 0.85

# 上传限制：单文件字节数上限（前端 nginx 另有 100m 限制，API 直连也必须自保）
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))

# CORS 白名单：同域反代默认不需要跨域；仅在明确配置时才放行
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

# 种子管理员初始密码：留空则首次启动随机生成并落盘，不再硬编码在源码中
SEED_ADMIN_PASSWORD = os.getenv("SEED_ADMIN_PASSWORD", "").strip()

# 应用日志级别
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
