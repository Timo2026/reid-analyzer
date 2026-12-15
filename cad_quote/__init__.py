"""CAD 报价流水线（DXF 解析 → 特征 → 成本 → 工时 → 报价单）。

零第三方运行时依赖，仅使用 Python 标准库。
"""

from __future__ import annotations

__all__ = [
    "config",
    "policy",
    "dxf",
    "features",
    "costing",
    "labor",
    "quote",
    "pdf",
    "orchestrator",
]

__version__ = "1.0.0"