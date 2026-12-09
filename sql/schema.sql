-- AIFLOW 数据库结构（PostgreSQL，运行库唯一口径）
-- 应用启动时 database.py::init_db 通过 create_all + 补列 + 建索引达到同等效果；
-- 本文件用于人工审阅、灾备重建与结构对照，索引定义须与 database.py::INDEX_DDL 一致。
-- 完整字段设计说明见 docs/02-database.md；登录认证与客户管理设计见 docs/04-auth-clients.md
-- 与 docs/02-database.md 保持同步（最近同步：2026-12-03）

CREATE TABLE tenants (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(200) NOT NULL,
    contact     VARCHAR(200),
    status      VARCHAR(20) NOT NULL DEFAULT 'active',   -- active / disabled
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP
);

CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id),
    username      VARCHAR(32)  NOT NULL,                  -- 同机构唯一
    password_hash VARCHAR(128) NOT NULL,                  -- bcrypt
    display_name  VARCHAR(100) NOT NULL DEFAULT '',
    role          VARCHAR(20)  NOT NULL DEFAULT 'operator',  -- admin / operator / viewer
    status        VARCHAR(20)  NOT NULL DEFAULT 'active',    -- active / disabled
    must_change_password INTEGER NOT NULL DEFAULT 0,
    token_version   INTEGER NOT NULL DEFAULT 0,            -- 改密/停用/降权递增，踢掉旧 JWT
    last_login_at   TIMESTAMP,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TIMESTAMP,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (username)                -- 全局唯一：登录时不依赖租户上下文
);

CREATE TABLE clients (
    id                SERIAL PRIMARY KEY,
    tenant_id         INTEGER NOT NULL REFERENCES tenants(id),
    name              VARCHAR(200) NOT NULL,       -- 企业全称，同机构内唯一
    short_name        VARCHAR(100),
    tax_no            VARCHAR(20),                 -- 统一社会信用代码（18 位）
    legal_person      VARCHAR(100),
    industry          VARCHAR(100),
    taxpayer_type     VARCHAR(20),                 -- general / small
    contact_name      VARCHAR(100),
    contact_phone     VARCHAR(50),
    contact_email     VARCHAR(200),
    address           VARCHAR(300),
    remark            VARCHAR(500),
    status            VARCHAR(20) NOT NULL DEFAULT 'active',  -- active / archived
    archived_at       TIMESTAMP,
    created_by        INTEGER REFERENCES users(id),
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP
);
CREATE INDEX idx_clients_tenant ON clients(tenant_id, status);
CREATE UNIQUE INDEX ux_clients_tenant_name  ON clients(tenant_id, name);
CREATE UNIQUE INDEX ux_clients_tenant_taxno ON clients(tenant_id, tax_no) WHERE tax_no <> '';

CREATE TABLE bank_accounts (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    kind            VARCHAR(20) NOT NULL,        -- bank / alipay / wechat
    bank_name       VARCHAR(200),
    account_no      VARCHAR(100),
    account_name    VARCHAR(200),
    currency        VARCHAR(10) NOT NULL DEFAULT 'CNY',
    opening_balance NUMERIC(18,2),
    opening_date    DATE,
    status          VARCHAR(20) NOT NULL DEFAULT 'active',
    remark          VARCHAR(500),
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_ba_client ON bank_accounts(tenant_id, client_id);

CREATE TABLE statements (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    account_id      INTEGER REFERENCES bank_accounts(id),
    source_type     VARCHAR(30) NOT NULL,        -- alipay_csv / wechat_csv / bank_excel / bank_pdf
    original_name   VARCHAR(300) NOT NULL,
    stored_path     VARCHAR(500) NOT NULL,
    file_hash       VARCHAR(64),                 -- SHA-256，重复上传识别
    file_size       INTEGER,
    period          VARCHAR(32),                 -- 文件交易日期范围：2026-11-03 或 2026-11-03 ~ 2026-12-18
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',  -- pending / parsing / done / failed
    row_count       INTEGER DEFAULT 0,
    review_count    INTEGER DEFAULT 0,
    error_message   TEXT,
    parse_ms        INTEGER,
    uploaded_by     INTEGER REFERENCES users(id),
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_statements_client ON statements(tenant_id, client_id, period);
CREATE INDEX idx_statements_hash   ON statements(tenant_id, client_id, file_hash);
-- 同客户同文件名唯一（失败记录除外，允许重试），与 database.py::INDEX_DDL 一致
CREATE UNIQUE INDEX ux_statements_client_name ON statements(tenant_id, client_id, original_name)
    WHERE status <> 'failed';

CREATE TABLE categories (
    id           SERIAL PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id),
    keywords     VARCHAR(500) NOT NULL,
    match_scope  VARCHAR(20) NOT NULL DEFAULT 'summary',  -- summary / counterparty / both
    category     VARCHAR(100) NOT NULL,
    priority     VARCHAR(10) NOT NULL DEFAULT '中',
    enabled      BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by   INTEGER REFERENCES users(id),
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP
);
CREATE INDEX idx_cat_tenant ON categories(tenant_id, enabled);

CREATE TABLE templates (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    name            VARCHAR(200) NOT NULL,
    source_type     VARCHAR(30) NOT NULL,
    format          VARCHAR(20) NOT NULL,        -- xlsx / csv / pdf_text / pdf_scan
    fingerprint     VARCHAR(64) NOT NULL,        -- 规范化表头的 SHA256，用于精确命中
    header_map      JSONB NOT NULL,              -- 字段名 -> 列位置映射
    sample_headers  JSONB,                       -- 首次见到的表头原文，便于人工确认
    origin          VARCHAR(20) DEFAULT 'keyword', -- keyword / llm / manual
    hit_count       INTEGER DEFAULT 0,
    last_hit_at     TIMESTAMP,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    confirmed       BOOLEAN NOT NULL DEFAULT FALSE,
    created_by      INTEGER REFERENCES users(id),
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP
);
CREATE INDEX idx_templates_fp ON templates(tenant_id, source_type, fingerprint);

CREATE TABLE transactions (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    statement_id    INTEGER NOT NULL REFERENCES statements(id),
    account_id      INTEGER REFERENCES bank_accounts(id),
    tx_date         DATE NOT NULL,
    summary         VARCHAR(500),
    counterparty    VARCHAR(300),
    counterparty_account VARCHAR(200),
    pay_method      VARCHAR(200),
    order_no        VARCHAR(100),                -- 商户单号/交易单号，强判重依据
    direction       VARCHAR(10) NOT NULL,        -- income / expense / internal
    amount          NUMERIC(18,2) NOT NULL,      -- 正数，方向由 direction 表达
    fee             NUMERIC(18,2) DEFAULT 0,
    balance         NUMERIC(18,2),
    category        VARCHAR(100),
    confidence      NUMERIC(4,3) DEFAULT 0.900,
    source_row      INTEGER,                     -- 原文件行号，便于溯源
    source_page     INTEGER,                     -- PDF 页码，从 1 开始
    extractor       VARCHAR(20) DEFAULT 'keyword',  -- template / keyword / llm
    template_id     INTEGER REFERENCES templates(id),
    status          VARCHAR(20) NOT NULL DEFAULT 'confirmed',  -- confirmed / review
    reviewed_by     INTEGER REFERENCES users(id),
    reviewed_at     TIMESTAMP,
    raw             JSON,                        -- 原始行整行留档
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_tx_client_period ON transactions(tenant_id, client_id, tx_date);
CREATE INDEX idx_tx_statement     ON transactions(statement_id);
CREATE INDEX idx_tx_order_no      ON transactions(tenant_id, client_id, order_no);
CREATE INDEX idx_tx_category      ON transactions(tenant_id, client_id, category);

CREATE TABLE review_tasks (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    transaction_id  INTEGER REFERENCES transactions(id),
    statement_id    INTEGER REFERENCES statements(id),
    template_id     INTEGER REFERENCES templates(id),
    issue_type      VARCHAR(50) NOT NULL,        -- balance_mismatch / duplicate / category_uncertain
                                                 -- / template_pending / parse_degraded
    detail          TEXT NOT NULL,
    suggestion      TEXT,
    payload         JSONB,                       -- 候选模板映射，人工确认后沉淀
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',  -- pending / resolved / ignored
    resolved_by     INTEGER REFERENCES users(id),
    resolved_at     TIMESTAMP,
    resolve_action  VARCHAR(30),                 -- confirm_template / edit_tx / mark_duplicate / ...
    resolve_note    VARCHAR(500),
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_review_pending ON review_tasks(tenant_id, client_id, status);

CREATE TABLE audit_logs (
    id          SERIAL PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id),
    user_id     INTEGER REFERENCES users(id),
    client_id   INTEGER REFERENCES clients(id),
    action      VARCHAR(50) NOT NULL,            -- login / password_change / client_archive / ...
    target      VARCHAR(200),
    detail      TEXT,
    ip          VARCHAR(64),
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_audit_tenant ON audit_logs(tenant_id, created_at);
CREATE INDEX idx_audit_user   ON audit_logs(tenant_id, user_id, created_at);
