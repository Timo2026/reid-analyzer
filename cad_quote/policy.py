"""报价级配置：损耗率 / 税率 / 币种 / 件数（商务数值一律外置 JSON）。

口径统一（见 ``docs/issue-1/spec.md`` 非功能要求）：损耗率与税率**不得**以函数默认值
形式硬编码在代码里；调用方不显式传参时，一律回落本配置，并把出处写进报价单
（``scrap_rate_provenance`` / ``totals.tax_rate_provenance``），保证「改配置即可变更口径」。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import ConfigError, load_json, require_number, require_text

__all__ = [
    "POLICY_SCHEMA",
    "QuotePolicy",
    "default_policy_path",
    "load_policy",
]

POLICY_SCHEMA = "cad_quote.policy/v1"

_REPO_ROOT = Path(__file__).resolve().parent.parent


def default_policy_path() -> Path:
    """返回仓库内默认的报价级配置文件路径。"""
    return _REPO_ROOT / "config" / "quote_policy.json"


@dataclass(frozen=True)
class QuotePolicy:
    """报价级商务口径（损耗率 / 税率 / 币种 / 件数）。"""

    scrap_rate: float
    tax_rate: float
    currency: str
    part_count: float
    provenance: str = ""

    def scrap_rate_provenance(self) -> str:
        return f"{self.provenance}#scrap_rate"

    def tax_rate_provenance(self) -> str:
        return f"{self.provenance}#tax_rate"


def load_policy(path: str | Path | None = None) -> QuotePolicy:
    """读取报价级配置；``path`` 缺省取 :func:`default_policy_path`。"""
    payload, display = load_json(path if path is not None else default_policy_path())
    context = f"{display} 的报价级配置"
    currency = require_text(payload, "currency", context)
    scrap_rate = require_number(payload, "scrap_rate", context, minimum=0.0)
    tax_rate = require_number(payload, "tax_rate", context, minimum=0.0)
    if tax_rate >= 1.0:
        raise ConfigError(f"{context} 的 tax_rate 必须小于 1（按小数比例），实际 {tax_rate}")
    part_count = require_number(payload, "part_count", context, minimum=0.0)
    return QuotePolicy(
        scrap_rate=scrap_rate,
        tax_rate=tax_rate,
        currency=currency,
        part_count=part_count,
        provenance=display,
    )