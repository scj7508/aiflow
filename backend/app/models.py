from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.types import JSON

from .database import Base


class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    contact = Column(String(200))
    status = Column(String(20), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime)


class User(Base):
    """登录成员。身份只来自登录态（JWT），用户名全局唯一（登录不依赖租户上下文）。"""

    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    username = Column(String(32), nullable=False, unique=True)
    password_hash = Column(String(128), nullable=False)  # bcrypt
    display_name = Column(String(100), nullable=False, default="")
    role = Column(String(20), nullable=False, default="operator")  # admin / operator / viewer
    status = Column(String(20), nullable=False, default="active")  # active / disabled
    must_change_password = Column(Boolean, nullable=False, default=False)
    token_version = Column(Integer, nullable=False, default=0)  # 改密/停用后递增，踢掉旧 token
    last_login_at = Column(DateTime)
    failed_attempts = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())


class Client(Base):
    """客户企业。归档=软删除（status=archived），历史台账与账单全部保留。"""

    __tablename__ = "clients"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)          # 企业全称，同机构内唯一
    short_name = Column(String(100))
    tax_no = Column(String(50))                         # 统一社会信用代码（18 位，可空）
    legal_person = Column(String(100))
    industry = Column(String(100))
    taxpayer_type = Column(String(20))                  # general / small
    contact_name = Column(String(100))
    contact_phone = Column(String(50))
    contact_email = Column(String(200))
    address = Column(String(300))
    remark = Column(String(500))
    status = Column(String(20), nullable=False, default="active")  # active / archived
    archived_at = Column(DateTime)
    created_by = Column(Integer)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime)


class BankAccount(Base):
    """客户银行/支付账户台账；登记期初余额后余额校验可升级为全量等式校验。"""

    __tablename__ = "bank_accounts"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)           # bank / alipay / wechat
    bank_name = Column(String(200))
    account_no = Column(String(100))
    account_name = Column(String(200))
    currency = Column(String(10), nullable=False, default="CNY")
    opening_balance = Column(Numeric(18, 2))
    opening_date = Column(Date)
    status = Column(String(20), nullable=False, default="active")
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())


class Statement(Base):
    __tablename__ = "statements"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("bank_accounts.id", ondelete="SET NULL"))  # 归属账户
    source_type = Column(String(30), nullable=False)
    original_name = Column(String(300), nullable=False)
    stored_path = Column(String(500), nullable=False)
    file_hash = Column(String(64))              # SHA-256，重复上传识别
    file_size = Column(Integer)
    period = Column(String(32))  # 文件交易日期范围，如 2026-11-03 ~ 2026-12-18
    status = Column(String(20), nullable=False, default="pending")
    row_count = Column(Integer, default=0)
    review_count = Column(Integer, default=0)
    error_message = Column(Text)
    parse_ms = Column(Integer)                  # 解析耗时（性能观测）
    uploaded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))  # 上传人
    created_at = Column(DateTime, server_default=func.now())


class Category(Base):
    __tablename__ = "categories"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    keywords = Column(String(500), nullable=False)
    match_scope = Column(String(20), nullable=False, default="summary")  # summary / counterparty / both
    category = Column(String(100), nullable=False)
    priority = Column(String(10), default="中")
    enabled = Column(Boolean, default=True)


class Template(Base):
    __tablename__ = "templates"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    name = Column(String(200), nullable=False)
    source_type = Column(String(30), nullable=False)
    format = Column(String(20), nullable=False)
    fingerprint = Column(String(64), nullable=False, index=True)
    header_map = Column(JSON, nullable=False)
    sample_headers = Column(JSON)
    origin = Column(String(20), default="keyword")  # keyword / llm / manual
    hit_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime)              # 最近命中时间（模板治理）
    enabled = Column(Boolean, default=True)
    confirmed = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())


class Transaction(Base):
    __tablename__ = "transactions"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    statement_id = Column(Integer, ForeignKey("statements.id"), nullable=False, index=True)
    tx_date = Column(Date, nullable=False)
    summary = Column(String(500))
    counterparty = Column(String(300))
    counterparty_account = Column(String(200))
    pay_method = Column(String(200))
    order_no = Column(String(100), index=True)  # 商户单号/交易单号，强判重依据
    direction = Column(String(10), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    fee = Column(Numeric(18, 2), default=0)
    balance = Column(Numeric(18, 2))
    category = Column(String(100))
    confidence = Column(Numeric(4, 3), default=0.900)
    source_row = Column(Integer)
    source_page = Column(Integer)  # PDF 页码，从 1 开始
    extractor = Column(String(20), default="keyword")  # keyword / template / llm
    template_id = Column(Integer, ForeignKey("templates.id"))
    status = Column(String(20), nullable=False, default="confirmed")
    reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))  # 人工复核确认人
    reviewed_at = Column(DateTime)
    raw = Column(JSON)                          # 原始行整行留档
    created_at = Column(DateTime, server_default=func.now())


class ReviewTask(Base):
    __tablename__ = "review_tasks"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id"))
    statement_id = Column(Integer, ForeignKey("statements.id"))
    template_id = Column(Integer, ForeignKey("templates.id"))
    issue_type = Column(String(50), nullable=False)
    detail = Column(Text, nullable=False)
    suggestion = Column(Text)
    payload = Column(JSON)
    status = Column(String(20), nullable=False, default="pending")
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))  # 处理人
    resolved_at = Column(DateTime)
    resolve_action = Column(String(30))         # confirm_template / edit_tx / mark_duplicate / ...
    resolve_note = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    user_id = Column(Integer)      # 操作人（系统动作为空）；软引用，避免用户删除连带问题
    client_id = Column(Integer)    # 操作涉及的客户（可空）
    action = Column(String(50), nullable=False)
    target = Column(String(200))
    detail = Column(Text)
    ip = Column(String(64))
    created_at = Column(DateTime, server_default=func.now())
