from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


# ---------- 认证与成员 ----------

class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str
    status: str
    must_change_password: bool
    last_login_at: datetime | None = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True


class LoginOut(BaseModel):
    token: str
    must_change_password: bool
    user: UserOut


class UserCreate(BaseModel):
    username: str
    display_name: str = ""
    role: str = "operator"          # admin / operator / viewer
    password: str


class UserPatch(BaseModel):
    role: str | None = None
    status: str | None = None       # active / disabled
    display_name: str | None = None
    password: str | None = None     # 重置密码


class UserList(BaseModel):
    items: list[UserOut]


class PasswordChange(BaseModel):
    old_password: str
    new_password: str


# ---------- 客户域 ----------

class ClientCreate(BaseModel):
    name: str
    short_name: str | None = None
    tax_no: str | None = None
    legal_person: str | None = None
    industry: str | None = None
    taxpayer_type: str | None = None      # general / small
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    address: str | None = None
    remark: str | None = None


class ClientPatch(BaseModel):
    name: str | None = None
    short_name: str | None = None
    tax_no: str | None = None
    legal_person: str | None = None
    industry: str | None = None
    taxpayer_type: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    address: str | None = None
    remark: str | None = None


class ClientOut(BaseModel):
    id: int
    name: str
    short_name: str | None = None
    tax_no: str | None = None
    legal_person: str | None = None
    industry: str | None = None
    taxpayer_type: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    address: str | None = None
    remark: str | None = None
    status: str = "active"
    statement_count: int = 0
    transaction_count: int = 0
    pending_review_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None

    class Config:
        from_attributes = True


class ClientList(BaseModel):
    total: int
    items: list[ClientOut]


class BankAccountCreate(BaseModel):
    kind: str                              # bank / alipay / wechat
    bank_name: str | None = None
    account_no: str | None = None
    account_name: str | None = None
    currency: str = "CNY"
    opening_balance: str | None = None
    opening_date: date | None = None
    remark: str | None = None


class BankAccountPatch(BaseModel):
    kind: str | None = None
    bank_name: str | None = None
    account_no: str | None = None
    account_name: str | None = None
    currency: str | None = None
    opening_balance: str | None = None
    opening_date: date | None = None
    status: str | None = None              # active / disabled
    remark: str | None = None


class BankAccountOut(BaseModel):
    id: int
    client_id: int
    kind: str
    bank_name: str | None = None
    account_no: str | None = None
    account_name: str | None = None
    currency: str = "CNY"
    opening_balance: str | None = None
    opening_date: date | None = None
    status: str = "active"
    remark: str | None = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ---------- 账单与交易 ----------

class StatementCreate(BaseModel):
    source_type: str
    period: str | None = None
    file_name: str


class StatementOut(BaseModel):
    id: int
    source_type: str
    status: str
    row_count: int
    review_count: int

    class Config:
        from_attributes = True


class ProgressStep(BaseModel):
    name: str
    status: str


class ProgressOut(BaseModel):
    id: int
    status: str
    steps: list[ProgressStep]
    row_count: int
    review_count: int


class TransactionOut(BaseModel):
    id: int
    statement_id: int | None = None
    tx_date: date
    summary: str | None
    counterparty: str | None
    counterparty_account: str | None = None
    pay_method: str | None = None
    order_no: str | None = None
    direction: str
    amount: str
    balance: str | None
    category: str | None
    confidence: str | None
    status: str
    source_row: int | None
    source_page: int | None = None
    extractor: str | None = None       # template / keyword / llm，便于追溯解析方式
    template_id: int | None = None
    reviewed_at: datetime | None = None

    class Config:
        from_attributes = True


class ReviewOut(BaseModel):
    id: int
    issue_type: str
    detail: str
    suggestion: str | None
    status: str
    statement_id: int | None = None
    template_id: int | None = None
    payload: dict | None = None
    resolve_action: str | None = None
    resolve_note: str | None = None
    resolved_at: datetime | None = None

    class Config:
        from_attributes = True


class ReviewResolve(BaseModel):
    action: str = Field(default="accept_suggestion")  # accept_suggestion / confirm_template / reject_template / ignore
    category: str | None = None
    amount: str | None = None
    header_map: dict | None = None
    note: str | None = None


class CategoryCreate(BaseModel):
    keywords: str
    category: str
    priority: str = "中"
    match_scope: str = "summary"       # summary / counterparty / both


class CategoryOut(BaseModel):
    id: int
    keywords: str
    match_scope: str = "summary"
    category: str
    priority: str
    enabled: bool

    class Config:
        from_attributes = True


class SummaryOut(BaseModel):
    period: str | None = None       # 旧账期参数回显（兼容旧调用）
    date_range: str = "全部日期"    # 当前交易日期筛选范围描述
    income: str
    expense: str
    net: str
    review_count: int
    by_category: list[dict]
