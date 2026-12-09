# 04 · 登录认证与客户管理（完整功能设计）

> 状态：设计稿，待实施。
> 关联：`01-architecture.md`（多租户模型）、`02-database.md`、`03-api.md`、`sql/schema.sql`。

## 1. 背景与现状差距

| 现状 | 差距 |
|---|---|
| `web/index.html` 是静态原型，无登录界面，任何人打开即见全部数据 | 缺认证：浏览器直接访问即拥有全部权限 |
| 「客户管理」只是侧边栏一个导航项，无列表、无新建、无编辑 | 客户（`clients` 表）只有 seed 写入的一条示例数据，无任何管理入口 |
| API 用请求头 `X-Tenant-Id` / `X-Client-Id` 声明身份 | 调用方可伪造任意租户头，安全模型不成立 |
| 无用户表、无角色、无密码 | 无法区分机构管理员 / 会计 / 只读用户 |

设计目标：**登录后才可使用系统；客户全生命周期（新建→编辑→归档）在界面内闭环；机构成员可管理。** 前端尚未接入真实 API，因此可以干净地废除请求头鉴权，不留兼容包袱。

## 2. 总体设计

```
浏览器（web/:8080）
  ├─ 登录页：用户名 + 密码 → POST /auth/login → JWT（localStorage）
  ├─ 所有 fetch 统一带 Authorization: Bearer <token>
  └─ 401 → 清除 token → 回登录页
api（FastAPI）
  ├─ get_current_user 依赖：解析 JWT → User(tenant_id, role)
  ├─ 租户上下文 = user.tenant_id（不再来自请求头）
  └─ 客户上下文 = 请求参数 / 路径中的 client_id，且必须属于当前租户
```

三条原则：

1. **身份只来自登录态**。`X-Tenant-Id` / `X-Client-Id` 请求头全部废弃；机构从 token 推导，客户从 URL/查询参数传入并校验归属，防止跨机构、跨客户越权。
2. **软删除**。客户归档（`status=archived`）而不是物理删除，历史台账、账单、审计记录全部保留。
3. **最小角色**。三类角色覆盖代账场景：`admin`（机构管理员）、`operator`（会计/操作员）、`viewer`（只读），不做更细的权限点。

## 3. 数据模型

### 3.1 新增 `users` 表

```sql
CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id),
    username      VARCHAR(32)  NOT NULL,              -- 3~32 位字母/数字/下划线
    password_hash VARCHAR(128) NOT NULL,              -- bcrypt
    display_name  VARCHAR(100) NOT NULL DEFAULT '',
    role          VARCHAR(20)  NOT NULL DEFAULT 'operator',  -- admin / operator / viewer
    status        VARCHAR(20)  NOT NULL DEFAULT 'active',    -- active / disabled
    must_change_password INTEGER NOT NULL DEFAULT 0,   -- 首次登录/重置后强制改密
    last_login_at   TIMESTAMP,
    failed_attempts INTEGER NOT NULL DEFAULT 0,       -- 连续失败计数（锁定用）
    locked_until    TIMESTAMP,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (username)               -- 全局唯一，登录不依赖租户上下文
);
```

### 3.2 `clients` 表扩展（完整版）

完整字段设计见 `02-database.md` §2.1，此处列实施要点：

```sql
-- 新增列（走 database.py::_migrate_add_columns 轻量迁移）
ALTER TABLE clients ADD COLUMN short_name    VARCHAR(100);
ALTER TABLE clients ADD COLUMN tax_no        VARCHAR(20);       -- 存量列由 VARCHAR(50) 收窄，语义固定为 18 位信用代码
ALTER TABLE clients ADD COLUMN legal_person  VARCHAR(100);
ALTER TABLE clients ADD COLUMN industry      VARCHAR(100);
ALTER TABLE clients ADD COLUMN taxpayer_type VARCHAR(20);       -- general / small
ALTER TABLE clients ADD COLUMN contact_name  VARCHAR(100);
ALTER TABLE clients ADD COLUMN contact_phone VARCHAR(50);
ALTER TABLE clients ADD COLUMN contact_email VARCHAR(200);
ALTER TABLE clients ADD COLUMN address       VARCHAR(300);
ALTER TABLE clients ADD COLUMN remark        VARCHAR(500);
ALTER TABLE clients ADD COLUMN status        VARCHAR(20) NOT NULL DEFAULT 'active';  -- active / archived
ALTER TABLE clients ADD COLUMN archived_at   TIMESTAMP;
ALTER TABLE clients ADD COLUMN created_by    INTEGER REFERENCES users(id);
ALTER TABLE clients ADD COLUMN updated_at    TIMESTAMP;
-- 同一机构内名称唯一；税号唯一但允许为空
CREATE UNIQUE INDEX ux_clients_tenant_name  ON clients(tenant_id, name);
CREATE UNIQUE INDEX ux_clients_tenant_taxno ON clients(tenant_id, tax_no) WHERE tax_no <> '';
```

配套新增 `bank_accounts` 表（客户银行/支付宝/微信账户台账，含期初余额），完整 DDL 见 `02-database.md` §2.2——账单可挂到具体账户，余额校验在登记了期初余额后升级为全量等式校验。

### 3.3 种子数据（`seed.py`）

首个机构初始化时创建管理员：`admin / Aiflow@2026`，`must_change_password=1`。首次登录强制改密后方可继续操作。

## 4. 认证与会话

- **算法**：bcrypt（`passlib`）；密码强度：≥8 位且同时含字母与数字。
- **Token**：JWT HS256，payload `{tenant_id, user_id, role, exp}`；有效期 12 小时，不提供刷新接口（本地部署，重新登录成本低）。
- **密钥**：环境变量 `AUTH_SECRET` 优先；未设置时首次启动自动生成并写入 `backend/data/.auth_secret`（随数据卷持久化，避免重启后全员掉线）。
- **防爆破**：同一用户名连续失败 5 次，锁定 10 分钟（`failed_attempts` / `locked_until`）；成功登录清零。
- **强制改密**：`must_change_password=1` 时，除改密接口外一切接口返回 403 + `code: "password_change_required"`。
- **审计**：登录成功/失败、锁定、改密、用户增改停、客户增改归档全部写 `audit_logs`。

## 5. 角色与权限矩阵

| 功能 | admin | operator | viewer |
|---|:---:|:---:|:---:|
| 登录、改自己密码 | ✓ | ✓ | ✓ |
| 查看客户列表/详情、台账、报表、模板 | ✓ | ✓ | ✓ |
| 上传账单、处理复核任务（含确认模板） | ✓ | ✓ | ✗ |
| 新建/编辑客户 | ✓ | ✓ | ✗ |
| 归档/恢复客户 | ✓ | ✗ | ✗ |
| 科目词典、模板启停 | ✓ | ✓ | ✗ |
| 成员管理（增删改、重置密码） | ✓ | ✗ | ✗ |

实现上做两层校验：路由级 `require_role("admin")` 依赖 + 写操作前的归属校验（`client.tenant_id == user.tenant_id`）。

## 6. 客户管理功能设计

### 6.1 客户列表（客户管理主页）

- 顶部：搜索框（名称/税号/联系人模糊匹配）+ 状态筛选（全部/正常/已归档）+ 「新建客户」按钮（admin/operator 可见）。
- 表格列：企业名称、统一社会信用代码、联系人/电话、**账单数、交易数、待复核数**（列表接口聚合返回）、状态、更新时间、操作（编辑 | 归档/恢复）。
- 分页：每页 20 条；归档客户默认不显示，切「已归档」筛选时可见。
- 点行进入该客户的工作台（现有上传/台账/复核/报表视图，顶栏显示当前客户名与可切换器）。

### 6.2 新建/编辑客户（同一抽屉表单复用）

| 字段 | 必填 | 校验 |
|---|:---:|---|
| 企业名称 | ✓ | 1~200 字符，同机构内不重复 |
| 简称 | ✗ | ≤100 字符，列表与切换器显示用 |
| 统一社会信用代码 | ✗ | 18 位 `[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}`，同机构唯一 |
| 法定代表人 | ✗ | ≤100 字符 |
| 所属行业 | ✗ | 下拉（制造业/商贸/服务业/建筑/餐饮/其他） |
| 纳税人类型 | ✗ | 下拉（一般纳税人 / 小规模纳税人） |
| 联系人 / 电话 | ✗ | 手机号或座机格式 |
| 邮箱 | ✗ | 邮箱格式 |
| 地址 / 备注 | ✗ | 长度限制 |

规则：税号重复、名称重复直接 422 并给中文错误提示；编辑归档客户仅允许「恢复」操作；所有变更写审计日志（记录变更字段）。

### 6.3 归档/恢复

归档需二次确认弹窗（明确提示：该客户的台账与历史账单保留，但不再出现在默认列表与上传入口）。恢复仅 admin。

### 6.4 成员管理（admin 专属视图）

- 列表：用户名、姓名、角色、状态、最近登录、操作（重置密码 | 停用/启用）。
- 新增成员：用户名（同机构唯一）、姓名、角色、初始密码（或「生成随机密码并展示一次」），`must_change_password=1`。
- 重置密码：admin 设新密码或生成随机密码；不可停用自己、不可降级最后一个 admin（服务端强制）。

## 7. API 规格

```
POST   /api/v1/auth/login            {username, password} → {token, must_change_password, user}
GET    /api/v1/auth/me               → 当前用户与机构信息
PUT    /api/v1/auth/password         {old_password, new_password}
GET    /api/v1/users                 （admin）
POST   /api/v1/users                 {username, display_name, role, password}
PATCH  /api/v1/users/{id}            {role? | status? | password?}   （admin）
GET    /api/v1/clients               ?keyword=&status=&page=&size=  含统计聚合
POST   /api/v1/clients               客户字段
GET    /api/v1/clients/{id}          详情（含统计与最近账单 5 条）
PATCH  /api/v1/clients/{id}          部分更新
POST   /api/v1/clients/{id}/archive  归档（admin）
POST   /api/v1/clients/{id}/restore  恢复（admin）
```

统一约定：鉴权失败 401；权限不足 403；校验失败 422（`detail` 为中文提示）；客户不存在或不属于当前租户一律 404（不泄露存在性）。

## 8. 前端改造（`web/index.html`）

1. **登录视图**：进入应用前的独立卡片页；登录成功存 token，加载机构名与用户信息。
2. **fetch 封装**：统一注入 `Authorization`；统一处理 401（回登录页）、403（提示权限不足）、`password_change_required`（弹出改密框）。
3. **顶栏**：机构名 + 当前客户切换器（从「客户管理」进入后锁定上下文）+ 当前用户/角色 + 退出按钮。
4. **客户管理视图真实化**：6.1/6.2/6.3 的列表、抽屉表单、确认弹窗。
5. **成员管理视图**（仅 admin 显示导航）：6.4。
6. 现有原型其余视图（上传/台账/复核/报表/解析规则）保留布局，数据改为真实 API。

## 9. 后端改造点

| 位置 | 改动 |
|---|---|
| `requirements.txt` | + `passlib[bcrypt]`、`pyjwt` |
| `models.py` | + `User`；`Client` 扩展字段 |
| `database.py` | 迁移加列（clients 扩展、users 建表走 `create_all`） |
| `seed.py` | 生成默认 admin |
| `config.py` | + `AUTH_SECRET` / `TOKEN_EXPIRE_HOURS` / 登录锁定参数 |
| `routers/` | + `auth.py`、`users.py`、`clients.py`；其余路由删除 `X-Tenant-Id` 头参数，改 `Depends(get_current_user)`；`client_id` 改查询/路径参数并校验归属 |
| `schemas.py` | + 登录/用户/客户请求响应模型 |
| `deploy/docker-compose.yml` | `api` 可选注入 `AUTH_SECRET`（缺省自动生成落盘） |

## 10. 实施步骤与验收标准

**步骤**：① auth + users API 与 JWT 依赖注入 → ② clients CRUD/归档/统计 → ③ 全部存量路由切换 token 鉴权、废除租户请求头 → ④ 前端登录页 + fetch 封装 + 客户管理/成员管理真实化 → ⑤ 单测与 e2e。

**验收标准**：

- [ ] 未登录访问任何 API 返回 401；前端直接打开被重定向到登录页。
- [ ] 种子 admin 首次登录强制改密；改密后正常使用。
- [ ] 连错 5 次密码，第 6 次被锁定 10 分钟（提示剩余时间）。
- [ ] admin 新建客户（含校验：重名/税号重复被拒绝）→ 列表可见且统计为 0 → 上传账单后统计增长。
- [ ] operator 可新建/编辑客户但看不到成员管理；viewer 只读、无上传与复核按钮。
- [ ] 归档客户后默认列表不显示、上传入口拒绝；恢复后回到列表。
- [ ] 停用成员立即无法通过 token 调用（401）；最后一个 admin 不可被降级/停用。
- [ ] 登录、改密、成员与客户变更全部可在审计日志中追溯。
- [ ] 现有解析链路（三级抽取、模板回流闭环、余额校验）回归全绿。
