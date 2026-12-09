"""本地 LLM 冷启动抽取器（Ollama，纯内网）。

只在规则关键词无法定位字段时调用。LLM 只输出「字段 → 列编号」的语义映射，
再由代码按索引取数；金额、日期等数值一律由代码按索引取，
既避免模型心算错账，也避免小模型数错列号。
调用地址限定为本机或 docker compose 内网主机名，不访问公网；
超时/异常时向上抛出，由编排层降级。
"""
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ... import config
from .base import Extractor, RawTransaction
from .table_reader import extract_by_map, find_header_row, is_map_valid, read_table

FIELDS = ["date", "amount", "balance", "summary", "counterparty", "direction", "status", "category", "income", "expense"]

PROMPT_TEMPLATE = """你是银行流水表格分析器。根据下面的列编号和样本数据，判断每列的业务含义。
只输出 JSON，不要解释文字。

列编号（格式：编号=表头文字）：
{columns}

样本数据行（每行按列编号顺序排列）：
{samples}

请识别这些字段分别在第几列，输出列编号（从 0 开始的整数），找不到填 null：
- date：交易日期，样本里是 2026-11-03 这类日期
- amount：交易金额，样本里是带小数点的钱数
- balance：账户余额，样本里也是钱数，但数值是逐行累计变化的
- summary：摘要/用途，样本里是"项目服务费"这类业务描述文字
- counterparty：交易对方，样本里是公司或商户名称
- direction：收支方向，样本里是"收入"或"支出"这类方向词
- status：交易状态，样本里是"成功""失败"
- category：交易分类
- income：收入金额单列（若金额不分收支两列则填 null）
- expense：支出金额单列（若金额不分收支两列则填 null）

判定要点：
* summary 是业务描述文字；direction 只能是"收入/支出/收/支"这类方向词，两者不能指向同一列。
* amount 与 balance 都是钱数，但 balance 逐行累计，amount 是本笔发生额。
* 值必须是 0 到 {max_col} 之间的整数，或 null；不要输出字段名、表头文字或其它内容。

只输出一个 JSON 对象，键必须且只能是：
date, amount, balance, summary, counterparty, direction, status, category, income, expense
值为列编号整数或 null，不要输出其它键，也不要照抄任何示例列号。
"""

# 方向列取值只能是这些词；由代码按样本数据判定，不依赖模型输出
DIRECTION_WORDS = (
    "收入", "支出", "收款", "付款", "入账", "出账", "转入", "转出",
    "贷记", "借记", "消费", "income", "expense", "credit", "debit",
)


def _direction_columns(samples: list[list[str]], n_cols: int) -> list[int]:
    """找出样本中「值主要为收入/支出类方向词」的列。"""
    found = []
    for i in range(n_cols):
        vals = [str(r[i]).strip() for r in samples if i < len(r) and str(r[i]).strip()]
        if not vals:
            continue
        hits = sum(1 for v in vals if any(w in v.lower() for w in DIRECTION_WORDS))
        if hits >= max(1, int(len(vals) * 0.6)):
            found.append(i)
    return found


def _to_decimal(text) -> Decimal | None:
    try:
        return Decimal(str(text).replace(",", "").replace("¥", "").strip())
    except (InvalidOperation, ValueError, TypeError):
        return None


def _balance_amount_columns(
    samples: list[list[str]], n_cols: int
) -> tuple[int | None, int | None]:
    """按硬等式找 (余额列, 金额列)：余额逐行累计，相邻差值绝对值 == 同行金额。

    扫描件表头常被 OCR 识别成乱码，小模型猜列不可靠；余额连续性是财务硬约束，
    由代码判定更稳。找不到时返回 (None, None)，保持模型原输出不变。
    """
    numeric: list[tuple[int, list[Decimal | None]]] = []
    for i in range(n_cols):
        vals = [(_to_decimal(r[i]) if i < len(r) else None) for r in samples]
        if sum(v is not None for v in vals) >= 3:
            numeric.append((i, vals))

    for bal_idx, bals in numeric:
        for amt_idx, amts in numeric:
            if bal_idx == amt_idx:
                continue
            matched = total = 0
            for k in range(1, min(len(bals), len(amts))):
                if bals[k] is None or bals[k - 1] is None or amts[k] is None:
                    continue
                total += 1
                delta = abs(abs(bals[k] - bals[k - 1]) - abs(amts[k]))
                if delta <= Decimal("0.01"):
                    matched += 1
            if total >= 2 and matched == total:
                return bal_idx, amt_idx
    return None, None


def _refine_mapping(
    mapping: dict[str, int | None], headers: list[str], samples: list[list[str]]
) -> dict[str, int | None]:
    """用样本数据硬特征纠正 LLM 映射，LLM 只负责语义候选。

    修正两类常见错误：
      ① 方向列/摘要列互指（把「资金流向」当成摘要，导致全部记为支出、余额校验失败）；
      ② 扫描件表头乱码时把「余额」列误判成 summary/income/expense，导致摘要变成金额数字。
    """
    n_cols = len(headers)

    # ① 方向列：取值只能是收入/支出类词
    dir_cols = _direction_columns(samples, n_cols)
    if dir_cols:
        true_dir = dir_cols[0]
        old_dir = mapping.get("direction")
        old_summary = mapping.get("summary")
        mapping["direction"] = true_dir
        if old_summary == true_dir:
            # 摘要被误指到方向列：与模型给出的 direction 列交换；无可交换则留空由代码兜底
            mapping["summary"] = old_dir if (old_dir is not None and old_dir != true_dir) else None

    # ② 余额/金额列：按逐行累计的硬等式判定
    bal_col, amt_col = _balance_amount_columns(samples, n_cols)
    if bal_col is not None:
        mapping["balance"] = bal_col
        if amt_col is not None:
            mapping["amount"] = amt_col
        for field in ("summary", "income", "expense", "category"):
            if mapping.get(field) == bal_col:
                mapping[field] = None
        # 摘要不能落在金额/余额这类纯数值列上；优先用模型标为 category 的描述列
        if mapping.get("summary") in (None, bal_col, amt_col):
            cat = mapping.get("category")
            mapping["summary"] = cat if cat not in (None, bal_col, amt_col) else None

    return mapping


def _extract_json(text: str) -> dict:
    """从模型输出中稳健地解析 JSON 对象。"""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError("LLM 未返回合法 JSON")


def _header_to_index(value, headers: list[str]) -> int | None:
    """把 LLM 给出的表头文本匹配为列索引；兼容模型误输出数字的情况。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "无"):
        return None
    # 模型偶尔仍输出列号，这里仅在确为合法整数时接受
    if text.isdigit():
        idx = int(text)
        return idx if 0 <= idx < len(headers) else None
    # 精确匹配优先，再做包含匹配
    for i, header in enumerate(headers):
        if header == text:
            return i
    for i, header in enumerate(headers):
        if text in header or header in text:
            return i
    return None


class LlmExtractor(Extractor):
    """本地模型冷启动抽取器。只在规则未命中时由 registry 调用。"""

    source_type = "llm_fallback"

    def propose_mapping(self, headers: list[str], samples: list[list[str]]) -> dict[str, int | None]:
        """调用本地 Ollama 生成列映射；只连本机地址。"""
        sample_text = "\n".join(" | ".join(row) for row in samples[: config.LLM_MAX_SAMPLE_ROWS])
        columns_text = "\n".join(f"{i}={h}" for i, h in enumerate(headers))
        prompt = PROMPT_TEMPLATE.format(
            columns=columns_text,
            samples=sample_text or "(无样本行)",
            max_col=max(len(headers) - 1, 0),
        )
        payload = {
            "model": config.LLM_MODEL,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "options": {"temperature": 0},
        }
        base_url = config.LLM_BASE_URL.rstrip("/")
        parsed = urlparse(base_url)
        # 白名单：本机地址，或 docker compose 内网服务名；任何公网地址一律拒绝
        allowed_hosts = {"127.0.0.1", "localhost", "::1", "ollama", "aiflow-ollama"}
        if parsed.scheme != "http" or (parsed.hostname or "").lower() not in allowed_hosts:
            raise ValueError(
                f"拒绝调用非本地模型地址：{base_url}。本地部署仅允许本机或 docker 内网服务"
            )
        # trust_env=False：忽略 HTTP_PROXY 等环境变量，确保只连内网 Ollama
        with httpx.Client(timeout=config.LLM_TIMEOUT, trust_env=False) as client:
            response = client.post(f"{base_url}/api/generate", json=payload)
            response.raise_for_status()
            data = _extract_json(response.json().get("response", ""))

        mapping = {field: _header_to_index(data.get(field), headers) for field in FIELDS}
        # LLM 只给语义候选，方向列等硬特征由代码按样本数据纠正
        mapping = _refine_mapping(mapping, headers, samples[: config.LLM_MAX_SAMPLE_ROWS])
        if not is_map_valid(mapping):
            raise ValueError("LLM 返回的列映射无效：缺少日期或金额列")
        return mapping

    def extract(self, path: Path) -> list[RawTransaction]:
        """完整流程：读表头 → LLM 出映射 → 按映射抽取。供 registry 兜底调用。"""
        rows = read_table(path)
        header_idx, headers = find_header_row(rows)
        mapping = self.propose_mapping(headers, rows[header_idx + 1 :])
        return extract_by_map(rows, header_idx, mapping)
