# AIFLOW · 自适应流水解析

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Coverage](https://img.shields.io/badge/coverage-91%25-brightgreen.svg)](#验证与回归)

把银行流水、支付宝/微信账单解析成统一、可复核的结构化台账。全链路本地运行，数据不出机器。

> 练手性质的开源项目。代码本身按 Apache 2.0 开放，欢迎提 issue、PR、加解析器。

## 它解决什么问题

代账机构和企业财务每月要把各种格式的银行对账单、支付账单手工录成台账。AIFLOW 把这些文件自动解析成统一交易表，并做分类、余额校验、对账和报表，异常项进入人工复核队列。

核心特点是**自适应**：不依赖预置的固定版式模板库。陌生版式先用规则关键词和表头指纹识别；仍不命中时，调用本地 Ollama 小模型只推断列映射（不进公网），人工确认后回流沉淀，下次同类文件直接走规则。

## 设计原则

1. **本地优先**：解析、存储、计算全部在本地容器完成；唯一的可选外部能力是本机 Ollama，且只传表头样本。
2. **硬字段靠规则**：金额、日期、余额由规则引擎提取，用余额等式和逐行连续性校验；模型只出候选，不拍板。
3. **金额用 Decimal**：全程禁用浮点，避免精度丢失。
4. **多租户隔离**：租户从 JWT token 推导，所有查询带租户过滤；角色分 admin / operator / viewer。
5. **可审计**：登录、上传、解析、复核、改密等关键操作全部留痕，时间统一存 UTC、展示转东八区。

## 功能

- 银行 Excel 表头映射解析（表头不在首行、合并单元格）
- 银行 PDF 文本层直读（pdfplumber）与扫描件本地 OCR（Tesseract 中文）
- 支付宝 CSV（GBK）、微信支付 CSV（UTF-8 BOM）
- 三级自适应解析链：表头指纹 → 规则关键词 → 本地 LLM 冷启动，人工确认后回流
- 余额等式与逐行连续性校验、重复单号检查、内部划转识别
- 科目词典分类 + 人工复核队列
- 交易台账按交易日期范围查询/筛选/导出（单文件可跨多个月）
- 客户/账户/成员管理、归档恢复、RBAC、审计日志
- 收支汇总报表（SQL 聚合）

## 快速开始

前置：Docker Engine + Compose v2（或 Docker Desktop）。无需在宿主机安装 Python / Ollama / Tesseract。

```bash
cp .env.example .env
# 编辑 .env：设置 POSTGRES_PASSWORD（必填），可选 AUTH_SECRET / SEED_ADMIN_PASSWORD
bash scripts/docker_start.sh          # Windows: scripts/docker_start.bat
```

或手动：

```bash
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build
```

启动后：

- Web 工作台：<http://localhost:8080>
- API 文档：<http://127.0.0.1:8017/docs>

编排四个服务：`api`（FastAPI，仅绑 127.0.0.1:8017）、`postgres`（仅内网可见）、`ollama` + `model-init`（本地模型，不映射宿主端口）、`web`（nginx 静态前端 + `/api` 反代）。

**首次登录**：账号 `admin`。初始密码取 `.env` 的 `SEED_ADMIN_PASSWORD`；留空则首次启动随机生成，明文打印在 API 日志并写入 `backend/data/.seed_password`。首次登录强制改密。

想直接看解析效果：`examples/` 下有七份**完全虚构**的样例账单（支付宝标准/跨月、微信、银行 Excel、文本 PDF、扫描件 PDF、陌生表头 CSV），清单与预期结果见 [examples/README.md](examples/README.md)。

## 目录结构

```
├── backend/
│   ├── app/
│   │   ├── main.py            # 应用入口
│   │   ├── config.py          # 配置（环境变量优先）
│   │   ├── database.py        # SQLAlchemy 引擎与会话
│   │   ├── models.py          # ORM 模型
│   │   ├── routers/           # API 路由
│   │   ├── services/          # 解析、校验、分类、模板回流
│   │   │   └── parsers/       # 各格式解析器与三级链路注册表
│   │   └── utils/             # 金额、编码、文件与网络工具
│   └── tests/                 # 单测、样例账单、验证脚本
├── web/                       # 原生 HTML/CSS/JS 前端
├── examples/                  # 虚构样例账单
├── docs/                      # 架构、数据库、接口、认证、开发计划
├── sql/schema.sql             # PostgreSQL DDL
├── deploy/                    # Dockerfile、Compose、nginx 配置
└── scripts/                   # 启动、备份、离线模型导入脚本
```

## 主要接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/auth/login` | 登录 |
| GET/POST | `/api/v1/clients` | 客户列表 / 新建 |
| POST | `/api/v1/statements` | 上传账单（异步解析） |
| GET | `/api/v1/statements/{id}/progress` | 查询解析进度 |
| GET | `/api/v1/transactions` | 查询交易台账（支持日期范围） |
| POST | `/api/v1/review-tasks/{id}/resolve` | 处理复核任务 |
| GET/POST | `/api/v1/rules/templates` | 模板列表 / 规则 |
| GET | `/api/v1/reports/summary` | 收支汇总 |

完整规格见 [docs/03-api.md](docs/03-api.md)。

## 验证与回归

```bash
docker compose --env-file .env -f deploy/docker-compose.yml exec -T api \
  python -m pytest backend/tests/test_*.py --cov=backend.app --cov-report=term-missing -q
# 当前：51 passed，覆盖率 91%
```

三级链路与模板回流的端到端验证脚本在 `backend/tests/`（`chain_check.py`、`loop_check.py`、`pdf_loop_check.py`、`e2e_check.py`），使用独立租户，可重复运行。

## 配置要点

| 变量 | 默认值 | 说明 |
|---|---|---|
| `POSTGRES_PASSWORD` | 无（必填） | compose 强制要求设置 |
| `AUTH_SECRET` | 自动生成落盘 | JWT 签名密钥，生产建议显式设置 |
| `SEED_ADMIN_PASSWORD` | 自动生成落盘 | 初始管理员密码 |
| `LLM_ENABLED` | `true` | 关闭后纯规则模式 |
| `LLM_MODEL` | `qwen2.5:3b` | 本地模型，模型不可用自动降级 |
| `MAX_UPLOAD_BYTES` | `104857600` | 单文件上传上限 |
| `CORS_ORIGINS` | 空 | 默认同域反代，不放行跨域 |

首次启动会拉取 `qwen2.5:3b`（约 1.9GB）；完全离线环境可预先导入模型卷，见旧版部署文档或 `scripts/offline_model_import.sh`。

## 安全说明

- 数据库口令、JWT 密钥、种子密码都不进代码仓库；`.env`、`backend/data/`、`*.db` 已被 `.gitignore` 排除。
- 上传做 100MB 上限 + 魔数校验；API 仅绑回环地址；数据库仅内网可见；CORS 默认全不放行。
- 审计日志通过 `X-Forwarded-For` / `X-Real-IP` 记录真实客户端 IP。
- 解析失败用 SAVEPOINT 回滚，不留脏数据。
- 漏洞请通过 issue 私下反馈，不要在公开 issue 里贴可复现的敏感数据。

## 已知边界

- 扫描件 OCR 在 CPU 上较慢（单页约 1–2 分钟），依赖系统 Tesseract 中文包。
- LLM 只做列映射推断，复杂版式的硬字段仍需人工复核确认。
- 默认数据库口令仅用于本地开发，生产必须通过 `POSTGRES_PASSWORD` 覆盖（启动时会打印警告）。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。提交即表示同意以 Apache 2.0 授权。

## 许可

Apache License 2.0 — 详见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。

本项目不包含任何真实客户数据。所有示例数据均为虚构。
