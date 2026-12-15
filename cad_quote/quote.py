"""报价单汇总：把特征、材料成本与工时汇总为结构化报价单（JSON / Markdown）。

schema 固定 ``cad_quote/v1``；合计口径：``小计 = 材料成本 + 人工成本``，
``税额 = 小计 × 税率``，``总价 = 小计 + 税额``。

税率与币种默认取报价级配置 ``config/quote_policy.json``（``tax_rate`` / ``currency``），
代码内不保留税率默认数值；显式传参时以入参为准，出处写进 ``totals.tax_rate_provenance`` /
``totals.currency_provenance``。

币种是 fail-closed 的：整张报价单只允许一个币种，任一行（材料行 / 工时行）的 ``currency``
与 ``totals.currency`` 不一致即 :class:`ConfigError`——本工具不含汇率换算，改标币种会把
「按 USD 单价算出的金额」标成 CNY 出单。

备注按语义分区：``notes`` 中文（默认口径 + 告警中文 + 调用方备注）、``notes_en`` 英文
（默认口径 + 告警 ``message_en``）、``notes_localized`` 只有中文的备注。PDF 逐条渲染
``notes_en``，``notes_localized`` 只汇总一行，避免中文被压成 ASCII 残片。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from .config import ConfigError
from .features import FeatureSummary
from .policy import QuotePolicy, load_policy

__all__ = ["QUOTE_SCHEMA", "DEFAULT_NOTES", "build_quote", "render_markdown"]

QUOTE_SCHEMA = "cad_quote/v1"

DEFAULT_NOTES: tuple[str, ...] = (
    "材料用量按净面积计算：外轮廓面积（按嵌套奇偶规则区分内外轮廓）− 孔洞面积"
    "（圆孔 + 内孔闭合轮廓）；净面积为 0 时计入告警；存在块引用（INSERT）时用量可能偏低。",
    "单价与工时定额来自 config/*.json 的占位值，非商务口径；每条成本行的 provenance 指向具体配置键，便于追溯与替换。",
    "PDF 采用内置 Helvetica 字体，正文为英文标签与数值；中文完整口径以 Markdown 版本为准。",
)

DEFAULT_NOTES_EN: tuple[str, ...] = (
    "Net material area = outer profile area (inner/outer split by nesting parity) - hole area "
    "(circles + inner closed contours); a zero net area is reported as a warning. Block "
    "references (INSERT) may make the usage estimate too low.",
    "Unit prices and labor norms come from placeholder values in config/*.json and are not "
    "commercial figures; each cost row's provenance points at the exact config key for traceability.",
    "The PDF uses the built-in Helvetica font, so its body is English labels plus numbers; see "
    "the Markdown quote for the full localized notes.",
)


def _require_row_currency(row: dict[str, Any], currency: str, subject: str) -> None:
    """校验成本行币种与报价币种一致（不做静默改写，也不捏造出处）。

    本工具不含汇率换算：把「按 USD 单价算出的金额」改标成 CNY 等于出示一个错误金额。
    因此行币种不一致一律 :class:`ConfigError`（fail-closed），而不是改写 formula 文案。
    行内缺少 ``currency``（外部构造的行）时按报价币种补齐，避免成为无币种裸金额。
    """
    previous = row.get("currency")
    if previous and previous != currency:
        raise ConfigError(
            f"{subject}的币种 {previous!r} 与报价币种 {currency!r} 不一致：本工具不做汇率换算，"
            "混用会把该行金额按错误币种出单。请统一 config/materials.json / "
            "config/labor_rates.json / config/quote_policy.json 的 currency"
            "（或用 --currency 指定与单价表一致的币种）后重试"
        )
    row["currency"] = currency


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_quote(
    *,
    source: dict[str, Any],
    features: FeatureSummary,
    material: dict[str, Any],
    labor: Sequence[dict[str, Any]],
    tax_rate: float | None = None,
    currency: str | None = None,
    generated_at: str | None = None,
    extra_notes: Iterable[str] | None = None,
    policy: QuotePolicy | None = None,
) -> dict[str, Any]:
    """汇总出 ``cad_quote/v1`` 报价单字典。

    ``tax_rate`` / ``currency`` 缺省（``None``）时取报价级配置。
    """
    resolved = policy
    if (tax_rate is None or currency is None) and resolved is None:
        resolved = load_policy()
    if tax_rate is None:
        tax_rate = resolved.tax_rate
        tax_rate_provenance = resolved.tax_rate_provenance()
    else:
        tax_rate_provenance = "调用方入参 tax_rate"
    if currency is None:
        currency = resolved.currency
        currency_provenance = (
            f"{resolved.provenance}#currency" if resolved.provenance else "报价级配置 currency"
        )
    else:
        currency_provenance = "调用方入参 currency"
    if tax_rate < 0:
        raise ValueError(f"税率（tax_rate）不得为负数，实际 {tax_rate}")
    if not currency:
        raise ValueError("currency 不能为空")

    material_cost = float(material["amount"])
    labor_cost = float(sum(line["amount"] for line in labor))
    subtotal = material_cost + labor_cost
    tax = subtotal * tax_rate
    total = subtotal + tax

    material_row = dict(material)
    labor_rows = [dict(line) for line in labor]
    # 整张报价单只允许一个币种：行币种不一致直接失败（不静默改写，更不做跨币种相加）。
    _require_row_currency(material_row, currency, "材料行")
    for line in labor_rows:
        _require_row_currency(line, currency, f"工时行 {line.get('process_id', '-')}")

    warnings = list(features.warnings)
    localized_extra = [str(note) for note in (extra_notes or [])]
    notes = list(DEFAULT_NOTES)
    notes.extend(warning.message for warning in warnings)
    notes.extend(localized_extra)
    # PDF 侧按语义分区渲染：英文备注逐条渲染，只有中文的备注不逐条压成 ASCII 残片，
    # 末尾汇总一行指向 Markdown 权威版本（不再用 notes[len(notes_en):] 位置切片猜测分区）。
    notes_en = list(DEFAULT_NOTES_EN)
    notes_en.extend(warning.message_en for warning in warnings if warning.message_en)
    notes_localized = localized_extra + [
        warning.message for warning in warnings if not warning.message_en
    ]

    return {
        "schema": QUOTE_SCHEMA,
        "source": dict(source),
        "features": features.as_dict(),
        "material": material_row,
        "labor": labor_rows,
        "totals": {
            "material_cost": material_cost,
            "labor_cost": labor_cost,
            "subtotal": subtotal,
            "tax_rate": tax_rate,
            "tax_rate_provenance": tax_rate_provenance,
            "tax": tax,
            "total": total,
            "currency": currency,
            "currency_provenance": currency_provenance,
        },
        "notes": notes,
        "notes_en": notes_en,
        "notes_localized": notes_localized,
        "generated_at": generated_at or _iso_now(),
    }


def _fmt(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}"


def render_markdown(quote: dict[str, Any]) -> str:
    """渲染为中文 Markdown（权威可读版本）。"""
    source = quote["source"]
    features = quote["features"]
    material = quote["material"]
    totals = quote["totals"]
    lines: list[str] = []

    lines.append(f"# 报价单 — {source.get('file_name', source.get('path', '未命名图纸'))}")
    lines.append("")
    lines.append("| 项目 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 图纸文件 | `{source.get('path', '-')}` |")
    lines.append(f"| DXF 版本 | {source.get('dxf_version', '-')} |")
    lines.append(f"| 图纸单位 | {source.get('units', '-')} |")
    lines.append(f"| 生成时间 | {quote.get('generated_at', '-')} |")
    lines.append(f"| 报价 schema | {quote.get('schema', '-')} |")
    lines.append("")

    lines.append("## 特征摘要")
    lines.append("")
    lines.append("| 实体类型 | 数量 |")
    lines.append("|---|---|")
    for entity_type, count in sorted(features.get("counts", {}).items()):
        lines.append(f"| {entity_type} | {count} |")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 切割总长度 | {_fmt(features.get('cut_length_mm', 0.0), 3)} mm |")
    lines.append(f"| 外轮廓面积 | {_fmt(features.get('closed_area_mm2', 0.0), 3)} mm² |")
    lines.append(f"| 内孔轮廓面积 | {_fmt(features.get('inner_contour_area_mm2', 0.0), 3)} mm² |")
    lines.append(f"| 孔洞面积合计 | {_fmt(features.get('hole_area_mm2', 0.0), 3)} mm² |")
    lines.append(f"| 净材料面积 | {_fmt(features.get('net_material_area_mm2', 0.0), 3)} mm² |")
    bbox = features.get("bbox_mm")
    if bbox:
        lines.append(
            f"| 包围盒 | {_fmt(bbox[0], 2)}, {_fmt(bbox[1], 2)} → "
            f"{_fmt(bbox[2], 2)}, {_fmt(bbox[3], 2)} mm |"
        )
    lines.append("")

    lines.append("## 材料成本")
    lines.append("")
    lines.append("| 材料 | 用量 | 单价 | 金额 | 计算过程 | 出处 |")
    lines.append("|---|---|---|---|---|---|")
    lines.append(
        f"| {material.get('material_name', material.get('material_id', '-'))} "
        f"(`{material.get('material_id', '-')}`) "
        f"| {_fmt(material.get('usage_quantity', 0.0), 6)} kg "
        f"| {_fmt(material.get('unit_price', 0.0))} {totals.get('currency', 'CNY')}/"
        f"{material.get('price_unit', 'kg')} "
        f"| {_fmt(material.get('amount', 0.0))} {totals.get('currency', 'CNY')} "
        f"| {material.get('formula', '-')} "
        f"| `{material.get('provenance', '-')}`"
        f"{(' / `' + material['scrap_rate_provenance'] + '`') if material.get('scrap_rate_provenance') else ''} |"
    )
    lines.append("")

    lines.append("## 工时")
    lines.append("")
    lines.append("| 工序 | 工程量 | 定额 | 工时 (h) | 时薪 | 金额 | 计算过程 | 出处 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for line in quote.get("labor", []):
        lines.append(
            f"| {line.get('process_name', line.get('process_id', '-'))} "
            f"| {_fmt(line.get('quantity', 0.0), 3)} {line.get('quantity_unit', '')} "
            f"| {_fmt(line.get('norm_hours_per_unit', 0.0), 4)} h/{line.get('quantity_unit', '')} "
            f"| {_fmt(line.get('hours', 0.0), 4)} "
            f"| {_fmt(line.get('hourly_rate', 0.0))} {totals.get('currency', 'CNY')}/h "
            f"| {_fmt(line.get('amount', 0.0))} {totals.get('currency', 'CNY')} "
            f"| {line.get('formula', '-')} "
            f"| `{line.get('provenance', '-')}` |"
        )
    lines.append("")

    currency = totals.get("currency", "CNY")
    lines.append("## 汇总")
    lines.append("")
    lines.append(f"| 项目 | 金额 ({currency}) |")
    lines.append("|---|---|")
    lines.append(f"| 材料成本 | {_fmt(totals['material_cost'])} |")
    lines.append(f"| 人工成本 | {_fmt(totals['labor_cost'])} |")
    lines.append(f"| 小计 | {_fmt(totals['subtotal'])} |")
    rate_source = totals.get("tax_rate_provenance")
    rate_label = f"税率 {_fmt(totals['tax_rate'], 2)}"
    if rate_source:
        rate_label += f"，出处 `{rate_source}`"
    lines.append(f"| 税额（{rate_label}） | {_fmt(totals['tax'])} |")
    lines.append(f"| **总价** | **{_fmt(totals['total'])}** |")
    lines.append("")

    lines.append("## 备注")
    lines.append("")
    for note in quote.get("notes", []):
        lines.append(f"- {note}")
    lines.append("")

    return "\n".join(lines)