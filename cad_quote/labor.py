"""工时计算：工序 × 工程量 × 工时定额（金额 = 工时 × 时薪），口径可追溯。

工程量单位（``unit``）：

* ``m``：按总切割长度（米）
* ``piece``：按件数（``part_count``）
* ``fixed``：按固定 1 次（如整单装配准备）
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .config import ConfigError, load_json, require_number, require_text
from .features import FeatureSummary

__all__ = ["ConfigError", "ProcessSpec", "SUPPORTED_UNITS", "load_processes", "compute_labor_cost"]

SUPPORTED_UNITS = ("m", "piece", "fixed")


@dataclass(frozen=True)
class ProcessSpec:
    id: str
    name: str
    name_en: str
    unit: str
    norm_hours_per_unit: float
    hourly_rate: float
    currency: str = "CNY"
    provenance: str = ""


def load_processes(path: str | Path) -> list[ProcessSpec]:
    """读取工时定额表，返回按配置顺序排列的工序列表。"""
    payload, display = load_json(path)
    currency = str(payload.get("currency") or "CNY").strip() or "CNY"
    items = payload.get("processes")
    if not isinstance(items, list) or not items:
        raise ConfigError(f"{path} 缺少非空的 processes 数组")

    processes: list[ProcessSpec] = []
    seen: set[str] = set()
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ConfigError(f"processes[{position}] 必须是 JSON 对象")
        process_id = require_text(item, "id", f"processes[{position}]")
        if process_id in seen:
            raise ConfigError(f"工序 id 重复: {process_id}")
        seen.add(process_id)
        context = f"processes[{process_id}]"
        unit = require_text(item, "unit", context)
        if unit not in SUPPORTED_UNITS:
            raise ConfigError(
                f"{context} 的 unit 不支持 {unit!r}（支持: {', '.join(SUPPORTED_UNITS)}）"
            )
        processes.append(
            ProcessSpec(
                id=process_id,
                name=str(item.get("name") or process_id),
                name_en=str(item.get("name_en") or process_id),
                unit=unit,
                norm_hours_per_unit=require_number(
                    item, "norm_hours_per_unit", context, minimum=0.0
                ),
                hourly_rate=require_number(item, "hourly_rate", context, minimum=0.0),
                currency=currency,
                provenance=f"{display}#processes[{process_id}]",
            )
        )
    return processes


def _quantity_for(spec: ProcessSpec, features: FeatureSummary, part_count: float) -> tuple[float, str]:
    if spec.unit == "m":
        return features.cut_length_mm / 1000.0, "m"
    if spec.unit == "piece":
        return part_count, "piece"
    return 1.0, "run"


def compute_labor_cost(
    features: FeatureSummary,
    processes: Sequence[ProcessSpec],
    *,
    part_count: float = 1.0,
    currency: str | None = None,
) -> list[dict[str, Any]]:
    """按工序顺序计算工时行（每行含工程量、定额、工时、金额、公式与出处）。

    ``currency`` 缺省时取工时配置顶层 ``currency``（``config/labor_rates.json#currency``），
    行 ``currency`` 与公式文案统一使用该币种。
    """
    if part_count < 0:
        raise ValueError(f"件数（part_count）不得为负数，实际 {part_count}")
    if currency is None:
        currency = processes[0].currency if processes else "CNY"
    if not currency:
        raise ValueError("currency 不能为空")

    lines: list[dict[str, Any]] = []
    for spec in processes:
        quantity, quantity_unit = _quantity_for(spec, features, part_count)
        hours = quantity * spec.norm_hours_per_unit
        amount = hours * spec.hourly_rate
        formula = (
            f"工程量 {quantity:.6f} {quantity_unit} × 定额 {spec.norm_hours_per_unit:.4f} h/"
            f"{quantity_unit} = {hours:.6f} h；工时成本 = {hours:.6f} h × "
            f"{spec.hourly_rate:.2f} {currency}/h = {amount:.2f} {currency}"
        )
        lines.append(
            {
                "process_id": spec.id,
                "process_name": spec.name,
                "process_name_en": spec.name_en,
                "quantity": quantity,
                "quantity_unit": quantity_unit,
                "norm_hours_per_unit": spec.norm_hours_per_unit,
                "hours": hours,
                "hourly_rate": spec.hourly_rate,
                "amount": amount,
                "currency": currency,
                "formula": formula,
                "provenance": f"{spec.provenance}.norm_hours_per_unit",
            }
        )
    return lines