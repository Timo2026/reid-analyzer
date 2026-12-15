"""材料成本计算：材料规格 × 用量 × 单价，过程与出处可追溯。

用量口径（写入报价单，供人工核对）：

* 板材（``form=plate``）：``用量(kg) = 净面积(m²) × 板厚(m) × 密度(kg/m³) × (1 + 损耗率)``
* 型材（``form=profile``）：``用量(kg) = 切割长度(m) × 线密度(kg/m) × (1 + 损耗率)``
* 净面积 = 外轮廓面积 − 孔洞面积（见 :mod:`cad_quote.features`）
* 损耗率默认取报价级配置 ``config/quote_policy.json#scrap_rate``（不硬编码），
  显式传参时以入参为准，出处写进 ``scrap_rate_provenance``
* 币种 = **单价所在币种** ``config/materials.json#currency``（不取报价级配置：单价表与
  报价币种本来就可能不一致），出处写进 ``currency_provenance``；显式 ``currency`` 与之
  不一致直接 :class:`ConfigError` —— 本工具不含汇率换算，改标币种等于出示错误金额
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .config import ConfigError, load_json, require_number, require_text
from .features import FeatureSummary
from .policy import QuotePolicy, load_policy

__all__ = ["ConfigError", "MaterialSpec", "load_materials", "compute_material_cost"]

SUPPORTED_FORMS = ("plate", "profile")


@dataclass(frozen=True)
class MaterialSpec:
    id: str
    name: str
    name_en: str
    form: str
    unit_price: float
    price_unit: str
    density_kg_per_m3: float | None = None
    thickness_mm: float | None = None
    linear_density_kg_per_m: float | None = None
    currency: str = "CNY"
    currency_provenance: str = ""
    provenance: str = ""


def _build_spec(
    item: dict[str, Any], context: str, display: str, currency: str
) -> MaterialSpec:
    material_id = require_text(item, "id", context)
    form = require_text(item, "form", context)
    if form not in SUPPORTED_FORMS:
        raise ConfigError(f"{context} 的 form 不支持 {form!r}（支持: {', '.join(SUPPORTED_FORMS)}）")
    unit_price = require_number(item, "unit_price", context, minimum=0.0)
    price_unit = str(item.get("price_unit") or "kg").strip() or "kg"
    estimate = dict(
        id=material_id,
        name=str(item.get("name") or material_id),
        name_en=str(item.get("name_en") or material_id),
        form=form,
        unit_price=unit_price,
        price_unit=price_unit,
        currency=currency,
        currency_provenance=f"{display}#currency",
        provenance=f"{display}#materials[{material_id}]",
    )
    if form == "plate":
        density = require_number(item, "density_kg_per_m3", context, minimum=0.0)
        thickness = require_number(item, "thickness_mm", context, minimum=0.0)
        if density == 0:
            raise ConfigError(f"{context} 的 density_kg_per_m3 不得为 0")
        if thickness == 0:
            raise ConfigError(f"{context} 的 thickness_mm 不得为 0")
        return MaterialSpec(**estimate, density_kg_per_m3=density, thickness_mm=thickness)
    linear = require_number(item, "linear_density_kg_per_m", context, minimum=0.0)
    if linear == 0:
        raise ConfigError(f"{context} 的 linear_density_kg_per_m 不得为 0")
    return MaterialSpec(**estimate, linear_density_kg_per_m=linear)


def load_materials(
    path: str | Path, *, required: tuple[str, ...] = ()
) -> dict[str, MaterialSpec]:
    """读取材料单价表，返回 ``{id: MaterialSpec}``。"""
    payload, display = load_json(path)
    currency = str(payload.get("currency") or "CNY").strip() or "CNY"
    items = payload.get("materials")
    if not isinstance(items, list) or not items:
        raise ConfigError(f"{path} 缺少非空的 materials 数组")
    materials: dict[str, MaterialSpec] = {}
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ConfigError(f"materials[{position}] 必须是 JSON 对象")
        spec = _build_spec(item, f"materials[{position}]", display, currency)
        if spec.id in materials:
            raise ConfigError(f"材料 id 重复: {spec.id}")
        materials[spec.id] = spec
    missing = [material_id for material_id in required if material_id not in materials]
    if missing:
        raise ConfigError(
            f"材料配置中缺少所需材料 {', '.join(missing)}（可用: {', '.join(sorted(materials))}）"
        )
    return materials


def _format_kg(value: float) -> str:
    return f"{value:.6f}"


def compute_material_cost(
    features: FeatureSummary,
    spec: MaterialSpec,
    *,
    scrap_rate: float | None = None,
    policy: QuotePolicy | None = None,
    currency: str | None = None,
) -> dict[str, Any]:
    """按材料口径计算一条可追溯的材料成本行。

    ``scrap_rate`` 缺省（``None``）时取报价级配置（默认 ``config/quote_policy.json``），
    代码内不保留损耗率默认数值。

    ``currency`` 缺省时取 **材料单价所在币种** ``config/materials.json#currency``
    （见 :attr:`MaterialSpec.currency`）——单价表币种才是金额口径，报价级配置的
    ``currency`` 属于整张报价单的展示币种，由 :func:`cad_quote.quote.build_quote` 校验一致。
    显式传入的 ``currency`` 与单价币种不一致时抛 :class:`ConfigError`：本工具不做汇率换算，
    把 EUR 单价算出的金额标注成 CNY 等于出示错误金额。
    """
    if scrap_rate is None:
        resolved = policy if policy is not None else load_policy()
        scrap_rate = resolved.scrap_rate
        scrap_rate_provenance = resolved.scrap_rate_provenance()
    else:
        if policy is not None:
            raise ConfigError("scrap_rate 与 policy 不可同时传入：损耗率口径只能有一个来源")
        scrap_rate_provenance = "调用方入参 scrap_rate"
    if scrap_rate < 0:
        raise ValueError(f"损耗率（scrap_rate）不得为负数，实际 {scrap_rate}")
    if currency is None:
        currency = spec.currency
        currency_provenance = spec.currency_provenance or f"{spec.provenance}#currency"
    else:
        if currency != spec.currency:
            raise ConfigError(
                f"材料 {spec.id} 的单价币种 {spec.currency!r} 与指定币种 {currency!r} 不一致："
                "本工具不做汇率换算，改标币种会把金额按错误币种出单。"
                f"请改用 {spec.currency!r} 币种的单价表，或统一 materials.json#currency 后再试"
            )
        currency_provenance = "调用方入参 currency"
    if not currency:
        raise ValueError("currency 不能为空")

    if spec.form == "plate":
        if not spec.density_kg_per_m3 or not spec.thickness_mm:
            raise ConfigError(f"板材 {spec.id} 缺少 density_kg_per_m3 / thickness_mm")
        net_area_m2 = features.net_material_area_mm2 / 1_000_000.0
        thickness_m = spec.thickness_mm / 1000.0
        base_usage = net_area_m2 * thickness_m * spec.density_kg_per_m3
        usage = base_usage * (1.0 + scrap_rate)
        formula = (
            f"净面积 {net_area_m2:.6f} m² × 板厚 {spec.thickness_mm:.1f} mm "
            f"× 密度 {spec.density_kg_per_m3:.1f} kg/m³ × (1 + 损耗 {scrap_rate:.2f}) "
            f"= {_format_kg(usage)} kg"
        )
        usage_basis = {
            "net_area_m2": net_area_m2,
            "thickness_mm": spec.thickness_mm,
            "density_kg_per_m3": spec.density_kg_per_m3,
        }
    else:
        if not spec.linear_density_kg_per_m:
            raise ConfigError(f"型材 {spec.id} 缺少 linear_density_kg_per_m")
        length_m = features.cut_length_mm / 1000.0
        usage = length_m * spec.linear_density_kg_per_m * (1.0 + scrap_rate)
        formula = (
            f"切割长度 {length_m:.6f} m × 线密度 {spec.linear_density_kg_per_m:.2f} kg/m "
            f"× (1 + 损耗 {scrap_rate:.2f}) = {_format_kg(usage)} kg"
        )
        usage_basis = {
            "cut_length_m": length_m,
            "linear_density_kg_per_m": spec.linear_density_kg_per_m,
        }

    amount = usage * spec.unit_price
    formula += (
        f"；材料成本 = {_format_kg(usage)} kg × {spec.unit_price:.2f} {currency}/{spec.price_unit} "
        f"= {amount:.2f} {currency}"
    )

    return {
        "material_id": spec.id,
        "material_name": spec.name,
        "material_name_en": spec.name_en,
        "form": spec.form,
        "usage_quantity": usage,
        "usage_unit": "kg",
        "usage_basis": usage_basis,
        "scrap_rate": scrap_rate,
        "scrap_rate_provenance": scrap_rate_provenance,
        "unit_price": spec.unit_price,
        "price_unit": spec.price_unit,
        "amount": amount,
        "currency": currency,
        "currency_provenance": currency_provenance,
        "formula": formula,
        "provenance": f"{spec.provenance}.unit_price",
    }


def resolve_material(materials: Mapping[str, MaterialSpec], material_id: str) -> MaterialSpec:
    try:
        return materials[material_id]
    except KeyError as exc:
        raise ConfigError(
            f"未知材料 {material_id}（可用: {', '.join(sorted(materials))}）"
        ) from exc