# 05 · 开发计划

> 状态：2026-12-03 制定。
> 前置设计：`01-architecture.md`（架构）、`02-database.md`（完整表结构）、`03-api.md`（接口）、`04-auth-clients.md`（认证与客户管理）。
> 当前基线（2026-12-03 更新）：M1~M5 已完成。后端解析链路全绿（模板回流闭环 11/11、扫描件 8/8、单测 15 passed、e2e 全 200），Docker Compose 四容器已部署；前端已真实化，登录/客户管理/成员管理/工作台/台账/复核/报表/规则/审计日志全部接真实接口，浏览器验收 19/19。

## 0. 总览与依赖关系

```
M1 认证与成员 ──┬──> M3 存量路由切 token ──┐
M2 客户域 ──────┤                          ├──> M6 集成回归 ──> M7 部署交付
                └──> M4 解析链路增强 ───────┤
M5 前端真实化（依赖 M1~M4 的接口稳定）──────┘
```

- M1 / M2 相互独立，可并行开发，但都先于 M3。
- M4 依赖 M2 的 `bank_accounts` 表；M3 依赖 M1/M2 的依赖注入和归属校验。
- M5 在 M1~M4 接口定型后集中做，避免前端返工。
- 每个里程碑完成即跑一次「里程碑验收」，M6 做全量回归（含解析闭环不被破坏）。

工作量标尺：S ≈ 一次会话内完成；M ≈ 1~2 个开发轮次；L ≈ 多轮次、需分步验证。

---

## M1 认证与成员管理（L，先行）

**目标**：登录后才可用系统；机构成员可管理；请求头鉴权彻底废弃的根基就绪。

| # | 任务 | 涉及文件 | 规模 |
|---|---|---|---|
| 1.1 | 依赖与配置：`passlib[bcrypt]`、`pyjwt` 进 requirements；`AUTH_SECRET`（缺省自动生成落盘 `backend/data/.auth_secret`）、`TOKEN_EXPIRE_HOURS`、锁定参数进 config | `requirements.txt`、`config.py`、`deploy/Dockerfile`（重装依赖） | S |
| 1.2 | `User` 模型 + `users` 建表 + seed 默认 admin（`admin / Aiflow@2026`，`must_change_password=1`） | `models.py`、`seed.py`、`database.py` | S |
| 1.3 | `routers/auth.py`：login（失败计数、锁定 10 分钟、成功清零）、me、password（改密后清 `must_change_password`，写审计） | 新增 `routers/auth.py`、`schemas.py` | M |
| 1.4 | `get_current_user` 依赖：JWT 解析 → User（校验 status=active、锁定过期），403 `password_change_required` 拦截 | 新增 `app/dependencies.py` 或并入 auth.py | S |
| 1.5 | `routers/users.py`：成员列表/新增/改角色/停用启用/重置密码；守住「不可停用自己、最后一个 admin 不可降级停用」；停用后 token 立即失效（每次请求查 User.status） | 新增 `routers/users.py` | M |
| 1.6 | 单测：登录成功/失败/锁定/强制改密/停用即 401/最后 admin 保护 | `backend/tests/test_auth.py` | S |

**验收**：04 文档验收标准第 1~3、7 条（未登录 401、强制改密、锁定、停用即失效、最后 admin 保护）。

## M2 客户域（L）

**目标**：客户信息全字段管理 + 账户台账，界面内的客户全生命周期闭环（接口层）。

| # | 任务 | 涉及文件 | 规模 |
|---|---|---|---|
| 2.1 | `Client` 模型扩列（02 文档 §2.1 全部字段）+ 轻量迁移；同机构名称/税号唯一（partial unique index） | `models.py`、`database.py` | S |
| 2.2 | `bank_accounts` 表 + CRUD（挂客户下；登记期初余额） | `models.py`、新增 `routers/bank_accounts.py` | M |
| 2.3 | `routers/clients.py`：分页列表（keyword/status 筛选 + 账单数/交易数/待复核数聚合）、详情（含统计与最近 5 条账单）、新建/编辑（税号 18 位正则、重名/重税号 422 中文提示）、archive/restore（admin） | 新增 `routers/clients.py`、`schemas.py` | M |
| 2.4 | 归档约束贯通：上传/查询接口拒绝已归档客户（404 语义：不存在或不属于当前租户） | 各路由 | S |
| 2.5 | 审计：客户增改归档、账户变更写 `audit_logs`（含变更字段摘要） | 各路由 + 公共写审计工具 | S |
| 2.6 | 单测：CRUD、唯一性冲突、归档后不可上传、统计聚合正确 | `backend/tests/test_clients.py` | S |

**验收**：04 文档验收标准第 4、6 条（接口层）；归档客户台账/报表仍可查。

## M3 存量路由切换 token 鉴权（M，关键改动）

**目标**：全部接口从 `X-Tenant-Id` 头改为 JWT 推导租户；客户上下文从查询/路径参数传入并校验归属。

| # | 任务 | 涉及文件 | 规模 |
|---|---|---|---|
| 3.1 | statements / transactions / review / rules / reports 路由删除 `X-Tenant-Id` 参数，改 `Depends(get_current_user)`；`X-Client-Id` 改 `client_id` 查询参数并校验归属（不属当前租户 → 404） | 全部存量 `routers/` | M |
| 3.2 | 角色校验挂载：写操作 `require_role("operator")`；成员管理/归档 `require_role("admin")`；viewer 全只读 | 各路由 | S |
| 3.3 | 存量测试脚本迁移：`e2e_check.py`、`chain_check.py`、`loop_check.py`、`pdf_loop_check.py`、`pdf_full_check.py` 改为先登录拿 token、带 Authorization 调用（保持租户隔离脚本逻辑不变，用各自独立租户+在该租户下建 admin 用户） | `backend/tests/*.py` | M |
| 3.4 | 回归：四个闭环脚本 + 单测 + e2e 全绿（**解析链路不被破坏是底线**） | — | S |

**验收**：任何接口不带 token 返回 401；伪造租户不可行；全部既有验证脚本在新鉴权下全绿。

## M4 解析链路增强（M，依赖 M2 表就绪）

**目标**：把 02 文档中解析链路相关的新字段落地，解析质量与可追溯性升级。

| # | 任务 | 涉及文件 | 规模 |
|---|---|---|---|
| 4.1 | statements 扩列落地：`file_hash`/`file_size`/`uploaded_by`/`parse_ms`/`review_count` 回写/`error_message`；上传去重（同客户同 hash 且已有 done 记录 → 409 + 提示原账单） | `routers/statements.py`、`services/ingest.py` | M |
| 4.2 | transactions 扩列落地：`order_no`/`counterparty_account`/`pay_method`/`fee`/`raw`（整行 JSON）；判重升级——有单号走强判重，无单号退回「日期+金额+摘要」组合 | `services/parsers/*`（RawTransaction 扩展）、`ingest.py`、`validator.py` | M |
| 4.3 | 复核闭环字段：`resolved_by/at/action/note` 回写；处理复核任务后同步回写交易 `reviewed_by/at`、交易状态 | `routers/review.py` | S |
| 4.4 | templates 加 `last_hit_at`（命中时更新）；categories 加 `match_scope`（分类器按 scope 匹配） | `templates.py`、`categorizer.py`、规则路由 | S |
| 4.5 | 期初余额校验升级：statement 关联账户且账户有 `opening_balance` 时做「期初+逐笔=期末」全量等式校验；否则保持逐行连续性（不破坏既有回归） | `validator.py` | S |
| 4.6 | 回归：四类来源冒烟 + 两个闭环脚本 + 单测全绿 | — | S |

**验收**：支付宝/微信样例的商户单号进 `order_no`；重复上传被拒；扫描件闭环仍 8/8。

## M5 前端真实化（L，依赖 M1~M4 接口定型）✅ 已完成 2026-12-03

**目标**：静态原型接到真实 API，成为可交付客户使用的应用。

**落地说明**：`web/index.html` 拆分为 `index.html`（骨架）+ `styles.css`（样式）+ `app.js`（鉴权封装、客户上下文、九个视图交互）。新增后端 `GET /api/v1/audit-logs`（admin 只读）以支撑审计追溯验收。上传为逐文件 POST，保留 409 去重提示；模板候选在复核页可编辑列映射后确认。台账账期默认留空（不限账期），避免刚上传的历史日期交易被筛选隐藏。

| # | 任务 | 涉及文件 | 规模 |
|---|---|---|---|
| 5.1 | 登录视图 + fetch 统一封装（注入 Authorization；401 回登录、403 提示、`password_change_required` 弹改密框） | `web/index.html`（或拆 `web/app.js`） | M |
| 5.2 | 顶栏：机构名、当前客户切换器、用户/角色、退出 | 同上 | S |
| 5.3 | 客户管理视图真实化：列表（搜索/筛选/统计列）+ 新建编辑抽屉（全字段表单）+ 归档/恢复二次确认 | 同上 | M |
| 5.4 | 成员管理视图（仅 admin 导航可见） | 同上 | M |
| 5.5 | 工作台/台账/复核/报表/解析规则五个既有视图接真实接口：上传（含去重提示）、台账分页与 `extractor` 标识、复核处理（含模板确认）、报表数字 | 同上 | L |
| 5.6 | 银行/支付账户登记入口（客户详情或工作台侧栏） | 同上 | S |

**验收**：04 文档验收标准全部在浏览器走通；无任何「假数据」残留。

## M6 集成回归与验收（S）

- 04 文档 §10 九条验收标准逐条核对勾选。
- 全量测试：`pytest`（解析器 + auth + clients 新单测）、`e2e_check`、`loop_check`（11/11）、`pdf_loop_check`（8/8）、四类来源冒烟。
- 审计抽检：登录/改密/客户变更/上传/复核处理均有记录。
- 安全抽检：停用用户 token 即刻失效、跨租户 client_id 404、viewer 无写权限。

## M7 部署交付（S）

- `docker compose up -d --build` 全量重建；`AUTH_SECRET` 支持在 `deploy/docker-compose.yml` 注入（缺省自动落盘数据卷）。
- README 更新：启动指引（含首次登录账号与强制改密提示）、离线部署补充 auth 相关说明。
- 验证离线路径：镜像 save/load + `offline_model_import.sh` 文档仍成立。

---

## 里程碑顺序与建议节奏

1. **第一轮**：M1（1.1→1.6 顺序做，1.6 单测先行卡行为）。
2. **第二轮**：M2 全部 + M1 复跑单测。
3. **第三轮**：M3（存量切换是高风险改动，脚本迁移 3.3 放在切换后立即做，别攒）。
4. **第四轮**：M4 全部 + 回归。
5. **第五、六轮**：M5 前端（工作量最大，按 5.1→5.3→5.5→5.2/5.4/5.6 插空推进）。
6. **收尾**：M6 + M7。

## 风险与对策

| 风险 | 对策 |
|---|---|
| M3 切换鉴权打崩存量闭环验证 | 3.3 与 3.1 同轮完成；每切一组路由跑一次对应脚本 |
| 数据库升级丢列/丢约束 | 新表走 create_all、加列走 `_migrate_add_columns`；索引统一走 `CREATE INDEX IF NOT EXISTS`，保证可重入。运行库为 PostgreSQL，单测用内存 SQLite 隔离 |
| 小模型场景下 raw 字段膨胀库体积 | raw 仅存原始行（单行 KB 级），量级可承受；若后续上万行/账单，把 raw 迁移到按账单归档的 JSON 文件 |
| 前端单文件膨胀难维护 | M5 已拆为 `index.html` + `styles.css` + `app.js`，Nginx 静态托管不变 |

---

## 实施记录与验收（2026-12-03）

**里程碑状态**：M1 认证与成员 ✅、M2 客户域 ✅、M3 存量路由切 token ✅、M4 解析链路增强 ✅、M5 前端真实化 ✅、M6 集成回归 ✅、M7 部署交付 ✅（镜像重建、README 更新；离线 save/load 流程保持原有文档）。

**本轮改动**：
- 新增 `backend/app/routers/audit.py`：`GET /api/v1/audit-logs`（admin 只读，按租户隔离，支持动作/用户/客户筛选与分页），并注册到 `main.py`。
- 前端从单文件静态原型拆为 `web/index.html`、`web/styles.css`、`web/app.js`；九个视图全部接真实 API，无假数据。统一 fetch 封装注入 Bearer token，处理 401 回登录、403 权限提示与 `password_change_required` 强制改密弹层。
- 复核页模板候选可编辑列序号后确认；viewer 会话不渲染任何复核处理按钮或输入控件。
- 台账账期筛选默认留空（不限账期），避免从进度页跳过来时刚上传的历史日期交易被隐藏。

**回归结果**：
| 项目 | 结果 |
|---|---|
| pytest（解析器 + auth + clients） | 15 passed |
| e2e_check.py（接口冒烟） | 全部 200；重复上传按设计返回 409 |
| loop_check.py（CSV 模板回流闭环） | 11/11 PASS |
| pdf_loop_check.py（扫描件闭环） | 8/8 PASS |
| 浏览器端到端（Edge + Playwright） | 19/19 PASS：登录、客户/成员/审计/台账/报表/规则/复核视图真实数据、上传闭环、模板确认、无 JS 错误 |
| 浏览器角色差异 | 14/14 PASS：强制改密、admin-only 导航隐藏、viewer 无新建/上传/复核按钮 |

**04 文档九条验收逐项核对**：
1. ✅ 未登录访问 API 返回 401；前端无 token 直接显示登录页（浏览器已验证）。
2. ✅ 种子 admin 首次登录强制改密，改密前业务接口 403 `password_change_required`，改密后可正常操作（单测 + 真实浏览器验证）。
3. ✅ 连续 5 次失败后锁定 10 分钟并提示剩余时间（单测覆盖）。
4. ✅ 客户 CRUD、重名/税号 422、列表统计聚合、上传后账单数增长（单测 + 浏览器验证）。
5. ✅ operator 可写客户但无成员管理入口；viewer 只读，无上传与复核按钮（14/14 浏览器角色验证）。
6. ✅ 归档后默认列表不显示、上传接口拒绝；恢复后回到列表（单测 + 前端二次确认交互）。
7. ✅ 停用成员 token 即刻失效（每次请求查库）；最后一个 admin 不可降级/停用（单测覆盖）。
8. ✅ 登录、改密、成员/客户变更、上传、复核处理均写审计日志，admin 可在前端查询（浏览器已验证"登录成功"记录）。
9. ✅ 解析链路回归全绿（15 passed / e2e 200 / 11/11 / 8/8）。

**备注**：浏览器验证使用开发库，上传的验证账单与临时成员（已停用）留在开发库中；客户现场部署应使用全新数据卷。
| 密钥/密码安全 | AUTH_SECRET 不进代码仓库（.gitignore `backend/data/`）；README 提示生产环境显式注入 |

---

## 后续变更：跨月流水按交易日期归属 + 审计时间东八区（2026-12-03）

**需求**：一个账单文件可能包含多个自然月，筛选口径从「账期」改为「交易日期范围」；审计日志按 UTC+8 显示。

**改动**：
- `transactions.py` 与 `reports.py` 新增 `start_date` / `end_date`，按每笔交易的 `tx_date` 过滤；保留 `period` 参数兼容既有回归脚本。`SummaryOut` 新增 `date_range` 回显。
- 上传不再要求账期；`ingest.py` 解析完成后按实际交易日期自动回填 `statement.period`（如 `2026-10-05 ~ 2026-12-28`），字段长度扩到 32（`models.py` + `sql/schema.sql`）。
- 前端上传去掉账期输入，台账与报表改为起止日期筛选，账单列表列头改为「交易日期范围」；`fmtTime` 统一按 `Asia/Shanghai` 渲染。
- `audit.py` 把数据库 UTC 时间转成带 `+08:00` 偏移的 ISO 字符串对外返回。
- 新增 `examples/支付宝账单_跨月明细.csv`（8 笔跨 10/11/12 月）。

**验证结果**：

| 项目 | 结果 |
|---|---|
| 改造专项脚本 | 16/16 PASS：跨月解析 8 笔、period 自动回填、按月 2/3/3、跨月区间 5、报表聚合与旧 `period` 兼容、审计时间带 `+08:00` 且与当前北京时间吻合 |
| 浏览器日期筛选专项（Edge + Playwright） | 12/12 PASS：上传无账期输入、台账/报表起止日期筛选与金额联动、审计时间显示东八区、无 JS 错误 |
| 主浏览器端到端回归 | 19/19 PASS |
| pytest / e2e / CSV 闭环 / PDF 闭环 | 15 passed / 全 200 / 11/11 / 8/8 |

---

## 后续变更：运行库统一切换 PostgreSQL（2026-12-03）

**需求**：运行库从 SQLite 全量切到 PostgreSQL，统一设计稿与运行库口径，并借此把设计稿索引落到运行库。

**改动**：
- `config.py`：`DATABASE_URL` 由环境变量注入，默认 `postgresql+psycopg2://aiflow:aiflow@localhost:5432/aiflow`（宿主机直连），compose 内注入 `postgres:5432` 地址；`psycopg2-binary` 加入依赖。
- `database.py`：去掉 SQLite 专用 `check_same_thread`，加 `pool_pre_ping`；`init_db()` 增加 `_create_indexes()`，落地 `sql/schema.sql` 的 15 条索引（含客户名称/税号唯一约束）；`Tenant` 补齐 `contact/status/updated_at` 与设计稿对齐。
- `deploy/docker-compose.yml`：新增 `postgres:16-alpine` 服务（仅内网可见、`postgres_data` 命名卷、`pg_isready` 健康检查），`api` 等待 DB healthy 后启动。
- 测试脚本 `_auth.py`/`loop_check.py`/`pdf_loop_check.py`：移除 `sqlite3` 硬编码路径，改用应用自身的 SQLAlchemy 连接 + `ON CONFLICT DO NOTHING`，方言无关。
- 单测仍用内存 SQLite 做隔离（非运行库）；文档与 DDL 头部同步为 PostgreSQL 口径。

**追加需求：同客户同文件名禁止重复上传**（2026-12-03）
- `statements.py` 在写文件前按 `(tenant_id, client_id, original_name)` 判定 409（失败记录允许重试），并保留 SHA-256 内容哈希兜底；新增部分唯一索引 `ux_statements_client_name ... WHERE status <> 'failed'` 防并发竞态。
- 验证脚本改用时间戳文件名 + 动态空行变体，不再靠固定内容绕过去重，可重复执行。

**切换中修复的真实缺陷**：
- PG 不支持 `Date LIKE` → 旧 `period` 参数改为 `[start, end)` 范围查询（`utils/encoding.py::period_bounds`），同时可命中索引。
- PG boolean 列不接受整数 `0` → 测试脚本统一改为绑定参数 `False`。
- PG 会话时区 Asia/Shanghai 导致审计时间双重 +8 → 数据库强制 UTC，展示层负责转东八区。
- nginx 缓存旧 upstream IP → 改用 Docker 内置 DNS 动态解析，重建 API 容器后无需重启 web。

**验证结果**：

| 项目 | 结果 |
|---|---|
| PG 切换与去重专项（容器内） | 11/11 PASS：连接串/版本、设计稿索引全部落库（含后加的去重唯一索引）、种子数据、同名 409、改名同内容 409、跨客户同名可上传、跨月入库 8 笔 |
| pytest / e2e / CSV 闭环 / PDF 闭环 / 三级链路 | 15 passed / 全 200 / 11/11 / 8/8 / 正常 |
| 主浏览器端到端（Edge） | 18/18 PASS，无 JS 错误 |
| 浏览器日期筛选专项 | 12/12 PASS，审计时间与当前北京时间差 24 秒 |
| 持久化 | 重启 PostgreSQL 后 70 笔交易完整保留 |

**架构加固与测试补齐**（2026-12-03）
- P0：上传改后台任务（请求不再被 OCR/LLM 阻塞，进度页 1.5s 轮询）；解析写入进 SAVEPOINT，失败只回滚交易数据；审计 IP 改读 `X-Forwarded-For/X-Real-IP`；CORS 改白名单，默认关闭。
- P1：`users.token_version` + JWT 版本校验（改密/重置/停用/降权即踢旧 token）；复核更新交易追加租户纵深过滤；报表求和与分类聚合下推 SQL；去重捕获 `IntegrityError` 返回 409；上传流式限量 + 魔数校验；DB 口令与种子密码环境变量化。
- P2：模板确认按 `source_type` 去重、相似度阈值 0.95、误命中自动降级；CSV 来源按表头特征加权识别；列表分页与 size 上限；账单删除接口 + 物理文件清理；上传/删除审计；`/health` 真实探活；每日 `pg_dump` 脚本；软引用补外键；内部划转识别；登录防计时枚举。
- 修复真实缺陷：`table_reader` 关键词顺序导致"收入金额"被通用 `amount` 抢占、方向误判为支出。
- 测试：新增 6 个测试文件，共 **51 例全通过**，`pytest --cov=backend.app` **覆盖率 91%**（`pytest-cov` 已入 requirements）。
- 真实 PG 环境复验：`/health` 200、异步上传返回 pending 后解析完成、台账/报表/复核/模板/LLM 状态全部 200。
