# 贡献指南

感谢你对 AIFLOW 的兴趣。这是一个练手性质的开源项目，欢迎任何形式的贡献。

## 贡献方式

- 报告 bug：给出复现步骤、输入文件类型（脱敏）、期望与实际结果、运行环境（OS / Docker 版本）。
- 新增解析器：优先支持通用格式；不要提交任何含真实账号、真实交易的数据或截图。
- 改进文档：架构、部署、接口文档都在 `docs/`。
- 补充测试：解析器测试放 `backend/tests/`，测试数据必须是完全虚构的。

## 开发环境

```bash
cp .env.example .env
# 设置 POSTGRES_PASSWORD
bash scripts/docker_start.sh          # Windows: scripts/docker_start.bat
docker compose --env-file .env -f deploy/docker-compose.yml exec api \
  python -m pytest backend/tests/test_*.py --cov=backend.app --cov-report=term-missing -q
```

目标：测试全绿，核心模块覆盖率 ≥ 90%。

## 提交规范

- `feat:` 新功能　`fix:` 修复　`docs:` 文档　`test:` 测试　`refactor:` 重构　`chore:` 杂项
- 一个提交只做一件事；涉及金额、日期、余额的改动必须附测试。

## 安全底线

- 禁止把 `.env`、`backend/data/`、任何数据库文件、上传原件、密钥提交到仓库（已被 `.gitignore` 排除）。
- 禁止在测试或示例中放真实银行流水、真实姓名、真实账号。
- `LLM_BASE_URL` 只允许本机或 compose 内网地址，不接受公网地址。

## 行为准则

友善、就事论事、尊重不同意见。不发布任何人身攻击、歧视性或违法内容。

## 许可

提交即表示你同意你的贡献以 Apache License 2.0 授权（见 `LICENSE`）。
