from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import DATABASE_URL

# check_same_thread 仅 SQLite 需要；PostgreSQL 用 pre_ping 应对连接被数据库重启中断
_is_sqlite = DATABASE_URL.startswith("sqlite")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    pool_pre_ping=True,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate_add_columns():
    """升级场景补齐新增列；全新 PostgreSQL 库由 create_all 建表后此处全部跳过。"""
    inspector = inspect(engine)
    if "templates" not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns("templates")}
    for name, ddl in [
        ("fingerprint", "VARCHAR(64)"),
        ("sample_headers", "JSON"),
        ("origin", "VARCHAR(20) DEFAULT 'keyword'"),
    ]:
        if name not in existing:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE templates ADD COLUMN {name} {ddl}"))

    if "transactions" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("transactions")}
        for name, ddl in [
            ("extractor", "VARCHAR(20) DEFAULT 'keyword'"),
            ("template_id", "INTEGER"),
            ("source_page", "INTEGER"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE transactions ADD COLUMN {name} {ddl}"))

    if "review_tasks" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("review_tasks")}
        for name, ddl in [
            ("statement_id", "INTEGER"),
            ("template_id", "INTEGER"),
            ("payload", "JSON"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE review_tasks ADD COLUMN {name} {ddl}"))

    if "clients" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("clients")}
        for name, ddl in [
            ("short_name", "VARCHAR(100)"),
            ("legal_person", "VARCHAR(100)"),
            ("industry", "VARCHAR(100)"),
            ("taxpayer_type", "VARCHAR(20)"),
            ("contact_name", "VARCHAR(100)"),
            ("contact_phone", "VARCHAR(50)"),
            ("contact_email", "VARCHAR(200)"),
            ("address", "VARCHAR(300)"),
            ("remark", "VARCHAR(500)"),
            ("status", "VARCHAR(20) DEFAULT 'active'"),
            ("archived_at", "TIMESTAMP"),
            ("created_by", "INTEGER"),
            ("updated_at", "TIMESTAMP"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE clients ADD COLUMN {name} {ddl}"))

    if "tenants" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("tenants")}
        for name, ddl in [
            ("contact", "VARCHAR(200)"),
            ("status", "VARCHAR(20) DEFAULT 'active'"),
            ("updated_at", "TIMESTAMP"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE tenants ADD COLUMN {name} {ddl}"))

    if "statements" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("statements")}
        for name, ddl in [
            ("account_id", "INTEGER"),
            ("file_hash", "VARCHAR(64)"),
            ("file_size", "INTEGER"),
            ("parse_ms", "INTEGER"),
            ("uploaded_by", "INTEGER"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE statements ADD COLUMN {name} {ddl}"))

    if "transactions" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("transactions")}
        for name, ddl in [
            ("extractor", "VARCHAR(20) DEFAULT 'keyword'"),
            ("template_id", "INTEGER"),
            ("source_page", "INTEGER"),
            ("counterparty_account", "VARCHAR(200)"),
            ("pay_method", "VARCHAR(200)"),
            ("order_no", "VARCHAR(100)"),
            ("fee", "NUMERIC(18,2) DEFAULT 0"),
            ("reviewed_by", "INTEGER"),
            ("reviewed_at", "TIMESTAMP"),
            ("raw", "JSON"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE transactions ADD COLUMN {name} {ddl}"))

    if "review_tasks" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("review_tasks")}
        for name, ddl in [
            ("statement_id", "INTEGER"),
            ("template_id", "INTEGER"),
            ("payload", "JSON"),
            ("resolved_by", "INTEGER"),
            ("resolved_at", "TIMESTAMP"),
            ("resolve_action", "VARCHAR(30)"),
            ("resolve_note", "VARCHAR(500)"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE review_tasks ADD COLUMN {name} {ddl}"))

    if "templates" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("templates")}
        for name, ddl in [
            ("last_hit_at", "TIMESTAMP"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE templates ADD COLUMN {name} {ddl}"))

    if "categories" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("categories")}
        for name, ddl in [
            ("match_scope", "VARCHAR(20) DEFAULT 'summary'"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE categories ADD COLUMN {name} {ddl}"))

    if "audit_logs" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("audit_logs")}
        for name, ddl in [
            ("user_id", "INTEGER"),
            ("client_id", "INTEGER"),
            ("ip", "VARCHAR(64)"),
        ]:
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE audit_logs ADD COLUMN {name} {ddl}"))

    # token_version：升级场景补列，旧 token 因 ver=0 与新版本不一致而自动失效
    if "users" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("users")}
        if "token_version" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN token_version INTEGER DEFAULT 0 NOT NULL"))


def check_db() -> bool:
    """轻量探活：/health 用，避免只返回 ok 却连不上数据库。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


# 与 sql/schema.sql 保持一致的运行期索引；启动即建，避免全表扫描
INDEX_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_clients_tenant ON clients(tenant_id, status)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_clients_tenant_name ON clients(tenant_id, name)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_clients_tenant_taxno "
    "ON clients(tenant_id, tax_no) WHERE tax_no <> ''",
    "CREATE INDEX IF NOT EXISTS idx_ba_client ON bank_accounts(tenant_id, client_id)",
    "CREATE INDEX IF NOT EXISTS idx_statements_client "
    "ON statements(tenant_id, client_id, period)",
    "CREATE INDEX IF NOT EXISTS idx_statements_hash "
    "ON statements(tenant_id, client_id, file_hash)",
    # 同客户同文件名唯一（失败记录除外，允许重试）；防止并发上传竞态
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_statements_client_name "
    "ON statements(tenant_id, client_id, original_name) WHERE status <> 'failed'",
    "CREATE INDEX IF NOT EXISTS idx_cat_tenant ON categories(tenant_id, enabled)",
    "CREATE INDEX IF NOT EXISTS idx_templates_fp "
    "ON templates(tenant_id, source_type, fingerprint)",
    "CREATE INDEX IF NOT EXISTS idx_tx_client_period "
    "ON transactions(tenant_id, client_id, tx_date)",
    "CREATE INDEX IF NOT EXISTS idx_tx_statement ON transactions(statement_id)",
    "CREATE INDEX IF NOT EXISTS idx_tx_order_no "
    "ON transactions(tenant_id, client_id, order_no)",
    "CREATE INDEX IF NOT EXISTS idx_tx_category "
    "ON transactions(tenant_id, client_id, category)",
    "CREATE INDEX IF NOT EXISTS idx_review_pending "
    "ON review_tasks(tenant_id, client_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_logs(tenant_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_user "
    "ON audit_logs(tenant_id, user_id, created_at)",
]


def _create_indexes():
    with engine.begin() as conn:
        for ddl in INDEX_DDL:
            conn.execute(text(ddl))


def init_db():
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _migrate_add_columns()
    _create_indexes()
