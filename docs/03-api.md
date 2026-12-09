# AIFLOW 接口规格

前缀：`/api/v1`。

## 鉴权（2026-12 起）

- **身份只来自登录态**：除 `POST /auth/login` 外，所有请求必须带 `Authorization: Bearer <JWT>`；未登录返回 401。
- 租户从 token 推导（不再使用 `X-Tenant-Id` 请求头）。
- 客户上下文从查询参数 `client_id` 传入，服务端校验归属；客户不存在或不属于当前租户一律 404。
- 角色权限：读接口所有登录角色可用；写接口（上传/复核/规则写/客户编辑）需 `admin`/`operator`；成员管理与客户归档/恢复仅 `admin`。
- 强制改密未完成时，除 `/auth/me`、`/auth/password` 外一律 403 + `{"detail":{"code":"password_change_required"}}`。
- 详细设计见 `04-auth-clients.md`。

## 认证

```
POST /auth/login     {username, password} → {token, must_change_password, user}
                     连续失败 5 次锁定 10 分钟（423）
GET  /auth/me        → {user, tenant}
PUT  /auth/password  {old_password, new_password}
```

## 成员管理（admin）

```
GET   /users            列表
POST  /users            {username, display_name, role, password}  首登强制改密
PATCH /users/{id}       {role? | status? | display_name? | password?}
      约束：不能停用自己；最后一个可用 admin 不可降级/停用；停用后 token 立即失效
```

## 客户管理

```
GET   /clients?keyword=&status=active|archived|all&page=&size=
      返回 total + items；每条含 statement_count / transaction_count / pending_review_count
GET   /clients/{id}                    详情（含统计）
GET   /clients/{id}/recent-statements  最近 5 条账单
POST  /clients                         新建（税号 18 位校验、同机构名称/税号唯一）
PATCH /clients/{id}                    部分更新（归档客户仅可恢复，编辑返回 400）
POST  /clients/{id}/archive            归档（admin，软删除，历史台账保留）
POST  /clients/{id}/restore            恢复（admin）
```

## 账户台账

```
GET   /clients/{id}/accounts           客户银行/支付宝/微信账户列表
POST  /clients/{id}/accounts           {kind: bank|alipay|wechat, bank_name?, account_no?,
                                        account_name?, opening_balance?, opening_date?}
PATCH /clients/{id}/accounts/{aid}     部分更新
```

## 上传账单

`POST /statements?client_id={id}`（multipart/form-data 上传文件，operator 以上）

一个账单文件可包含多个自然月的交易，上传时**不需要指定账期**。解析完成后按每行交易的 `tx_date` 自动计算并回填 `statement.period`（如 `2026-10-05 ~ 2026-12-28`）。旧的 `period=2026-11` 参数仍兼容，传了则保留原值。

返回 statement id 与状态 `pending`——解析在后台任务中执行，请求不等待 OCR/LLM。上传做大小上限（默认 100MB，返回 413）与魔数校验（返回 400）。同客户下**文件名相同**即返回 409（无论内容是否变化，避免重复导入）；改名但内容哈希相同也返回 409 兜底；仅之前解析失败的同名账单允许重试。归档客户上传返回 400。

`DELETE /statements/{id}?client_id={id}`（admin 专属）删除账单并级联清理交易、复核任务与物理文件，写审计日志。

`GET /statements?client_id={id}&page=1&size=50` 支持分页，`size` 上限 200。

## 解析进度

`GET /statements/{id}/progress?client_id={id}`

```json
{
  "id": 1,
  "status": "done",
  "steps": [
    {"name": "预处理", "status": "done"},
    {"name": "字段抽取", "status": "done"},
    {"name": "一致性校验", "status": "done"},
    {"name": "分类入库", "status": "done"}
  ],
  "row_count": 184,
  "review_count": 12
}
```

## 交易台账

`GET /transactions?client_id={id}&start_date=2026-11-01&end_date=2026-11-30&direction=expense&keyword=房租&page=1&size=50`

按**交易日期**过滤（作用于每笔交易的 `tx_date`），`start_date` / `end_date` 可单独或组合使用，留空表示不限。一个账单文件跨月时，交易会按各自日期落入不同区间。旧参数 `period=2026-11` 仍兼容。

返回分页交易列表。金额以字符串形式返回，避免前端精度丢失。

每条交易带 `extractor`（`template` 模板命中 / `keyword` 规则解析 / `llm` 冷启动）与 `template_id`，可追溯该行的解析方式；`statement_id` 关联所属账单，`source_page` 为 PDF 页码溯源（非 PDF 为 `null`）。

## 复核任务

`GET /review-tasks?client_id={id}&status=pending`

`POST /review-tasks/{id}/resolve?client_id={id}`（operator 以上）

```json
{
  "action": "accept_suggestion",
  "category": "房租物业",
  "amount": "6000.00",
  "note": "已核对原始凭证"
}
```

处理完成后，若修改了字段映射，自动沉淀为模板候选。

## 规则管理

`GET /rules/categories` — 列出科目分类词典
`POST /rules/categories` — 新增分类规则（operator 以上）

```json
{
  "keywords": "房租,租金,物业",
  "category": "房租物业",
  "priority": "高"
}
```

`GET /rules/templates` — 列出版式模板
`PATCH /rules/templates/{id}` — 调整列映射/启停/确认状态（operator 以上）
`GET /rules/llm-status` — 本地模型配置（纯内网地址）

## 报表汇总

`GET /reports/summary?client_id={id}&start_date=2026-11-01&end_date=2026-11-30`

与台账一致按交易日期聚合；`start_date` / `end_date` 留空表示全部日期。旧参数 `period=2026-11` 仍兼容。

```json
{
  "period": null,
  "date_range": "2026-11-01 ~ 2026-11-30",
  "income": "128640.00",
  "expense": "96318.50",
  "net": "32321.50",
  "by_category": [{"category": "房租物业", "amount": "36000.00"}],
  "review_count": 12
}
```

## 审计日志

`GET /audit-logs?action=&user_id=&client_id=&limit=50&offset=0`（仅 admin）

`created_at` 统一返回带 `+08:00` 偏移的东八区时间（数据库内部存 UTC）。

```json
{
  "total": 128,
  "items": [
    {
      "id": 12,
      "action": "client_create",
      "target": "client:3",
      "detail": "新建客户 杭州启明科技有限公司",
      "user_id": 1,
      "user_name": "系统管理员",
      "client_id": 3,
      "ip": "172.18.0.1",
      "created_at": "2026-12-03T10:10:11+08:00"
    }
  ]
}
```

`limit` 上限 200。登录成功/失败、改密、成员与客户增删改归档、账户变更、账单上传、复核处理均写入 `audit_logs`，按租户隔离查询。

## 统一错误语义

| 状态码 | 含义 |
|---|---|
| 401 | 未登录 / token 过期 / 账号停用 |
| 403 | 权限不足，或 `password_change_required` |
| 404 | 资源不存在或不属于当前租户（不区分） |
| 422 | 字段校验失败（detail 为中文提示） |
| 423 | 登录连续失败被锁定 |
