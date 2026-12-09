# 02 · 数据库设计（完整版）

> 运行库统一为 PostgreSQL（compose 服务 `postgres`，命名卷 `postgres_data`）。`sql/schema.sql` 为完整 DDL；应用启动时由 `database.py::init_db` 通过 SQLAlchemy `create_all` 建表、补齐新增列并创建全部索引，两者需保持同步。
> 本文档是所有表的**完整字段设计**；登录/成员相关见表 1，其余均为流水解析链路表。

## 0. 表关系总览

```
tenants（机构）
 ├── users（登录成员）────────── created_by 审计引用
 ├── clients（客户企业）
 │     ├── bank_accounts（客户银行/支付账户）
 │     ├── statements（账单文件）
 │     │     └── transactions（交易记录）── raw 原始行留存
 │     └── review_tasks（复核任务）→ transaction_id / statement_id / template_id
 ├── categories（科目词典）
 ├── templates（版式模板）──────── transactions.template_id 引用
 └── audit_logs（审计日志）
```

解析链路中表的写入顺序：
`bank_accounts`（可选登记账户）→ `statements`（上传即建，status=pending）→ `templates`（三级链路判定）→ `transactions`（批量写入）→ `review_tasks`（校验/低置信/候选模板）→ `audit_logs`。

---

## 1. 租户与账号

### 1.1 tenants（机构）

```sql
CREATE TABLE tenants (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(200) NOT NULL,              -- 机构名称（代账公司/企业）
    contact     VARCHAR(200),                       -- 机构联系人
    status      VARCHAR(20) NOT NULL DEFAULT 'active',  -- active / disabled
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP
);
```

### 1.2 users（登录成员，新增）

```sql
CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id),
    username      VARCHAR(32)  NOT NULL,            -- 3~32 位字母/数字/下划线，全局唯一（登录不依赖租户上下文）
    password_hash VARCHAR(128) NOT NULL,            -- bcrypt
    display_name  VARCHAR(100) NOT NULL DEFAULT '',
    role          VARCHAR(20)  NOT NULL DEFAULT 'operator',  -- admin / operator / viewer
    status        VARCHAR(20)  NOT NULL DEFAULT 'active',    -- active / disabled
    must_change_password INTEGER NOT NULL DEFAULT 0,  -- 首次登录/重置后强制改密
    token_version   INTEGER NOT NULL DEFAULT 0,       -- 改密/停用/降权递增，旧 JWT 立即失效
    last_login_at   TIMESTAMP,
    failed_attempts INTEGER NOT NULL DEFAULT 0,      -- 连续失败计数（锁定用）
    locked_until    TIMESTAMP,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (username)               -- 全局唯一：登录只输用户名，不依赖租户上下文
);
```

设计说明见 `04-auth-clients.md` §3、§4。

---

## 2. 客户域

### 2.1 clients（客户企业，完整版）

```sql
CREATE TABLE clients (
    id                SERIAL PRIMARY KEY,
    tenant_id         INTEGER NOT NULL REFERENCES tenants(id),
    name              VARCHAR(200) NOT NULL,        -- 企业全称，同机构内唯一
    short_name        VARCHAR(100),                 -- 简称（列表/切换器显示用）
    tax_no            VARCHAR(20),                  -- 统一社会信用代码（18 位）
    legal_person      VARCHAR(100),                 -- 法定代表人
    industry          VARCHAR(100),                 -- 所属行业（下拉可选）
    taxpayer_type     VARCHAR(20),                  -- general / small（一般纳税人/小规模纳税人）
    contact_name      VARCHAR(100),                 -- 联系人
    contact_phone     VARCHAR(50),                  -- 电话（手机号或座机）
    contact_email     VARCHAR(200),
    address           VARCHAR(300),                 -- 注册/办公地址
    remark            VARCHAR(500),
    status            VARCHAR(20) NOT NULL DEFAULT 'active',  -- active / archived（归档=软删除）
    archived_at       TIMESTAMP,                    -- 归档时间（恢复时清空）
    created_by        INTEGER REFERENCES users(id), -- 建档人
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP
);
CREATE INDEX idx_clients_tenant ON clients(tenant_id, status);
CREATE UNIQUE INDEX ux_clients_tenant_name  ON clients(tenant_id, name);
CREATE UNIQUE INDEX ux_clients_tenant_taxno ON clients(tenant_id, tax_no) WHERE tax_no <> '';
```

要点：
- **唯一性**：同机构内企业全称唯一；税号唯一但允许为空（个体户/未办证客户），用 partial unique index 表达。
- **软删除**：归档只是 `status=archived`，历史 `statements` / `transactions` / `review_tasks` 全部保留、报表可查；默认列表和上传入口过滤归档客户。
- `created_by` 落建档人，配合 `audit_logs` 追溯。

### 2.2 bank_accounts（客户银行/支付账户，新增）

代账场景下同一客户往往有多个账户（基本户、一般户、支付宝、微信商户号），账单需要挂到具体账户下，余额校验也需要期初余额。

```sql
CREATE TABLE bank_accounts (
    id             SERIAL PRIMARY KEY,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id),
    client_id      INTEGER NOT NULL REFERENCES clients(id),
    kind           VARCHAR(20) NOT NULL,           -- bank / alipay / wechat
    bank_name      VARCHAR(200),                   -- 开户行（alipay/wechat 为空）
    account_no     VARCHAR(100),                   -- 账号（尾号或完整号）
    account_name   VARCHAR(200),                   -- 户名
    currency       VARCHAR(10) NOT NULL DEFAULT 'CNY',
    opening_balance NUMERIC(18,2),                 -- 期初余额（余额校验基准，可空）
    opening_date   DATE,                           -- 期初余额对应日期
    status         VARCHAR(20) NOT NULL DEFAULT 'active',
    remark         VARCHAR(500),
    created_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_ba_client ON bank_accounts(tenant_id, client_id);
```

余额校验策略：有 `opening_balance` 时做「期初 + 逐笔 = 期末」全量等式校验；没有时退化为逐行连续性校验（现状行为，不破坏已有回归）。

---

## 3. 账单与交易（解析链路核心）

### 3.1 statements（账单文件）

```sql
CREATE TABLE statements (
    id               SERIAL PRIMARY KEY,
    tenant_id        INTEGER NOT NULL REFERENCES tenants(id),
    client_id        INTEGER NOT NULL REFERENCES clients(id),
    account_id       INTEGER REFERENCES bank_accounts(id),   -- 归属账户（可空，向后兼容）
    source_type      VARCHAR(30) NOT NULL,     -- alipay_csv / wechat_csv / bank_excel / bank_pdf
    original_name    VARCHAR(300) NOT NULL,    -- 用户上传时的原始文件名
    stored_path      VARCHAR(500) NOT NULL,    -- 服务器存储路径（UUID 文件名）
    file_hash        VARCHAR(64),              -- SHA-256，重复上传识别
    file_size        INTEGER,                  -- 字节
    period           VARCHAR(20),              -- 账期 2026-11
    status           VARCHAR(20) NOT NULL DEFAULT 'pending',
                     -- pending / parsing / done / failed
    row_count        INTEGER DEFAULT 0,        -- 成功入库交易数
    review_count     INTEGER DEFAULT 0,        -- 本账单产生的待复核数（冗余，列表直读）
    error_message    TEXT,                     -- failed 时的失败原因
    parse_ms         INTEGER,                  -- 解析耗时（性能观测）
    uploaded_by      INTEGER REFERENCES users(id),
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_statements_client ON statements(tenant_id, client_id, period);
CREATE INDEX idx_statements_hash   ON statements(tenant_id, client_id, file_hash);
```

要点：
- **file_hash 去重**：同一客户重复上传同一文件（SHA-256 相同且已有 done 记录）直接 409 拒绝并提示原账单信息，避免台账重复。
- `review_count` 是冗余计数，客户列表统计和账单列表不再每次 COUNT 交易表。
- `uploaded_by` 与审计日志共同回答「这份账单是谁传的」。

### 3.2 transactions（交易记录）

```sql
CREATE TABLE transactions (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    statement_id    INTEGER NOT NULL REFERENCES statements(id),
    account_id      INTEGER REFERENCES bank_accounts(id),   -- 冗余自 statement，查询免 JOIN
    tx_date         DATE NOT NULL,
    summary         VARCHAR(500),             -- 摘要/用途描述
    counterparty    VARCHAR(300),             -- 交易对方
    counterparty_account VARCHAR(200),        -- 交易对方账号（银行账单常有）
    pay_method      VARCHAR(200),             -- 支付方式/收付款账户（支付宝「收/付款方式」、微信「支付方式」）
    order_no        VARCHAR(100),             -- 商户单号/交易单号（重复交易识别的强依据）
    direction       VARCHAR(10) NOT NULL,     -- income / expense / internal
    amount          NUMERIC(18,2) NOT NULL,   -- 正数，方向由 direction 表达
    fee             NUMERIC(18,2) DEFAULT 0,  -- 手续费（银行账单常见，可空）
    balance         NUMERIC(18,2),            -- 账单余额列（可空）
    category        VARCHAR(100),             -- 科目（词典/历史相似度归类）
    confidence      NUMERIC(4,3) DEFAULT 0.900,  -- 分类置信度，低于阈值进复核
    source_row      INTEGER,                  -- 原文件行号，溯源定位
    source_page     INTEGER,                  -- PDF 页码，从 1 开始
    extractor       VARCHAR(20) DEFAULT 'keyword',  -- template / keyword / llm（解析方式）
    template_id     INTEGER REFERENCES templates(id),
    status          VARCHAR(20) NOT NULL DEFAULT 'confirmed',  -- confirmed / review
    reviewed_by     INTEGER REFERENCES users(id),  -- 人工复核确认人
    reviewed_at     TIMESTAMP,
    raw             JSON,                     -- 原始行整行留档（审计与二次解析）
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_tx_client_period ON transactions(tenant_id, client_id, tx_date);
CREATE INDEX idx_tx_statement     ON transactions(statement_id);
CREATE INDEX idx_tx_order_no      ON transactions(tenant_id, client_id, order_no);
CREATE INDEX idx_tx_category      ON transactions(tenant_id, client_id, category);
```

要点：
- **金额纪律**：`NUMERIC(18,2)` + Python `Decimal`，禁用 float（既有原则）。
- **重复识别升级**：现状靠「日期+金额+摘要」组合判重；新增 `order_no`（支付宝/微信均有商户单号）后，单号相同即强重复，判重命中率显著提高。
- **raw 留档**：整行原始值存 JSON，复核界面可对照原文件，字段后续扩展（如备注列）无需改表即可回溯。
- **reviewed_by / reviewed_at**：复核任务处理完成后回写交易，形成「谁确认的这条记录」闭环。
- `direction=internal`：内部划转（本机构自有账户互转），报表时剔除，避免虚增收入/支出。

### 3.3 templates（版式模板）

```sql
CREATE TABLE templates (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    name            VARCHAR(200) NOT NULL,    -- 模板名（如「工行-对公流水」）
    source_type     VARCHAR(30) NOT NULL,     -- 绑定来源类型
    format          VARCHAR(20) NOT NULL,     -- xlsx / csv / pdf_text / pdf_scan
    fingerprint     VARCHAR(64) NOT NULL,     -- 归一化表头 SHA-256，精确命中
    header_map      JSONB NOT NULL,           -- 字段名 -> 列位置映射（抽取依据）
    sample_headers  JSONB,                    -- 首见表头原文，人工确认展示用
    origin          VARCHAR(20) DEFAULT 'keyword',  -- keyword / llm / manual
    hit_count       INTEGER DEFAULT 0,        -- 命中次数
    last_hit_at     TIMESTAMP,                -- 最近命中时间（模板治理：长期未命中可停用）
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    confirmed       BOOLEAN NOT NULL DEFAULT FALSE,  -- 人工确认后才参与精确命中
    created_by      INTEGER REFERENCES users(id),
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP
);
CREATE INDEX idx_templates_fp ON templates(tenant_id, source_type, fingerprint);
```

要点：`last_hit_at` 是新增治理字段——模板多了之后，运营需要知道哪些模板从未/很久没命中，可以停用或删除；`created_by` 区分系统沉淀和某人手工维护。

### 3.4 review_tasks（复核任务）

```sql
CREATE TABLE review_tasks (
    id              SERIAL PRIMARY KEY,
    tenant_id       INTEGER NOT NULL REFERENCES tenants(id),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    transaction_id  INTEGER REFERENCES transactions(id),   -- 交易级问题
    statement_id    INTEGER REFERENCES statements(id),     -- 文件级问题（解析降级等）
    template_id     INTEGER REFERENCES templates(id),      -- template_pending 确认后回写
    issue_type      VARCHAR(50) NOT NULL,
                    -- balance_mismatch / duplicate / category_uncertain
                    -- / template_pending / parse_degraded
    detail          TEXT NOT NULL,            -- 中文问题描述
    suggestion      TEXT,                     -- 系统建议
    payload         JSONB,                    -- 候选模板映射等上下文数据
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',  -- pending / resolved / ignored
    resolved_by     INTEGER REFERENCES users(id),
    resolved_at     TIMESTAMP,
    resolve_action  VARCHAR(30),              -- confirm_template / edit_tx / mark_duplicate / ...
    resolve_note    VARCHAR(500),             -- 处理备注
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_review_pending ON review_tasks(tenant_id, client_id, status);
```

要点：新增 `resolved_by / resolved_at / resolve_action / resolve_note` 四个处理字段——现状确认模板后只在任务上回写 `template_id`，缺少「谁在何时以什么方式处理」的记录，复核工作量和绩效无法统计。

### 3.5 categories（科目词典）

```sql
CREATE TABLE categories (
    id           SERIAL PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id),
    keywords     VARCHAR(500) NOT NULL,      -- 逗号分隔关键词列表
    match_scope  VARCHAR(20) NOT NULL DEFAULT 'summary',  -- summary / counterparty / both
    category     VARCHAR(100) NOT NULL,      -- 科目名称（同机构内唯一）
    priority     VARCHAR(10) NOT NULL DEFAULT '中',   -- 高/中/低，决定匹配顺序
    enabled      BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by   INTEGER REFERENCES users(id),
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP
);
CREATE INDEX idx_cat_tenant ON categories(tenant_id, enabled);
```

要点：新增 `match_scope`——现状只对摘要做关键词匹配；实际里「交易对方=物业公司」也应收物业费科目，scope 字段让词典规则可指定匹配范围（both 时任一命中即算）。

---

## 4. 审计与治理

### 4.1 audit_logs（审计日志）

```sql
CREATE TABLE audit_logs (
    id          SERIAL PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id),
    user_id     INTEGER REFERENCES users(id),   -- 操作人（系统动作为空）
    client_id   INTEGER REFERENCES clients(id), -- 操作涉及的客户（可空）
    action      VARCHAR(50) NOT NULL,           -- login / login_failed / password_change
                                                -- / user_create / client_create / client_archive
                                                -- / statement_upload / review_resolve / ...
    target      VARCHAR(200),                   -- 目标对象标识（如 client:12、template:3）
    detail      TEXT,                           -- 变更前后摘要（JSON 或文本）
    ip          VARCHAR(64),                    -- 来源 IP
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_audit_tenant ON audit_logs(tenant_id, created_at);
CREATE INDEX idx_audit_user   ON audit_logs(tenant_id, user_id, created_at);
```

### 4.2 保留与清理策略（建议）

| 数据 | 策略 |
|---|---|
| `statements` 原始文件 | 永久保留在数据卷（财务凭据属性），不自动清理 |
| `transactions.raw` | 随交易永久保留 |
| `audit_logs` | 永久保留；量大后按年归档到冷表 |
| `templates` | 可停用，不物理删除（历史交易有 template_id 引用） |

## 5. 迁移与实现约定

- 全新部署：compose 启动空库 → `init_db()` 用 `create_all` 建表 → `_migrate_add_columns()` 补列（新库全部跳过）→ `_create_indexes()` 建 16 条运行期索引（与 `sql/schema.sql` 一致）。
- 运行库会话时区强制 UTC（`postgres -c timezone=UTC`），时间列存 UTC；审计接口与前端按东八区展示，避免双重偏移。
- `ux_statements_client_name` 为部分唯一索引：`WHERE status <> 'failed'`，保证同客户同文件名唯一且允许失败重试；API 层另有 SHA-256 哈希兜底。
- 连接串由 `DATABASE_URL` 环境变量注入，容器内指向 `postgres:5432`，宿主机直连开发默认 `localhost:5432`；驱动为 `psycopg2-binary`。
- 升级加列仍走 `_migrate_add_columns()`，索引用 `CREATE INDEX IF NOT EXISTS` 保证可重入；结构变更需同步 `models.py`、`sql/schema.sql` 与本文档。
- 单元测试用内存 SQLite 做隔离（非运行库），生产与闭环验证脚本全部走同一份 PostgreSQL。
- 实施顺序与字段落地时点见 `04-auth-clients.md` §10。
