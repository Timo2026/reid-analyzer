"""结构化告警：每条告警带稳定 ``code`` + 中文 ``message`` + 英文 ``message_en``。

为什么要结构化（而不是只存一段中文）：

* PDF 用内置 Helvetica（无中文字形），把中文告警压成 ASCII 只能留下高度（mm）、
  实体类型名这类数字与字母碎片（例如 ``- 0 LWPOLYLINE/POLYLINE 0.000 mm``），
  读者无法判断告警内容；因此 PDF 侧一律按 :attr:`WarningEntry.message_en` 渲染。
* Markdown / 报价单 ``notes`` 继续使用中文原文，AB 两侧语义一致、可对账。
* ``code`` 让下游（报价单 JSON、告警看板、测试）能按语义筛选，而不必匹配文案。

英文模板集中在本模块维护：新增告警只改这里，渲染层（``cad_quote.pdf``）无需改动。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "WarningEntry",
    "degenerate_arc",
    "encoding_non_utf8",
    "header_missing_acadver",
    "header_missing_insunits",
    "insert_not_expanded",
    "polyline_bulge_approximated",
    "polyline_vertex_count_mismatch",
    "polyline_vertex_skipped",
    "units_unitless",
    "unsupported_entities",
    "zero_net_area_holes_exceed_outer",
    "zero_net_area_no_outer_contour",
]

# 告警码（稳定标识，供 JSON 消费方与测试按语义筛选：改文案不影响筛选）
CODE_UNSPECIFIED = "unspecified"
CODE_DEGENERATE_ARC = "degenerate_arc"
CODE_POLYLINE_BULGE = "polyline_bulge_approximated"
CODE_POLYLINE_VERTEX_MISMATCH = "polyline_vertex_count_mismatch"
CODE_POLYLINE_VERTEX_SKIPPED = "polyline_vertex_skipped"
CODE_INSERT_NOT_EXPANDED = "insert_not_expanded"
CODE_UNSUPPORTED_ENTITIES = "unsupported_entities"
CODE_HEADER_MISSING_INSUNITS = "header_missing_insunits"
CODE_UNITS_UNITLESS = "units_unitless"
CODE_ENCODING_NON_UTF8 = "encoding_non_utf8"
CODE_HEADER_MISSING_ACADVER = "header_missing_acadver"
CODE_ZERO_NET_AREA_NO_OUTER = "zero_net_area_no_outer_contour"
CODE_ZERO_NET_AREA_HOLES_EXCEED = "zero_net_area_holes_exceed_outer"


@dataclass(frozen=True)
class WarningEntry:
    """一条告警：``code`` 稳定标识 + 中英文双语正文。"""

    code: str
    message: str
    message_en: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "message_en": self.message_en}

    @classmethod
    def from_payload(cls, payload: Any) -> "WarningEntry":
        """兼容三种输入：:class:`WarningEntry` / 结构化 dict / 历史纯文本字符串。"""
        if isinstance(payload, cls):
            return payload
        if isinstance(payload, dict):
            message = str(payload.get("message") or payload.get("message_en") or "")
            return cls(
                code=str(payload.get("code") or CODE_UNSPECIFIED),
                message=message,
                message_en=str(payload.get("message_en") or ""),
            )
        text = str(payload)
        return cls(code=CODE_UNSPECIFIED, message=text, message_en="")

    def __str__(self) -> str:
        return self.message


def degenerate_arc(index: int, angle: float) -> WarningEntry:
    return WarningEntry(
        code=CODE_DEGENERATE_ARC,
        message=(
            f"ARC（第 {index} 个实体）起止角相同（start=end={angle:g}°）："
            "按退化圆弧处理（弧长 0），请核对原始图纸角度"
        ),
        message_en=(
            f"ARC (entity #{index}) has identical start and end angle (start=end={angle:g} deg): "
            "treated as a degenerate arc with zero length; verify the source drawing."
        ),
    )


def polyline_bulge_approximated(index: int, entity_type: str) -> WarningEntry:
    return WarningEntry(
        code=CODE_POLYLINE_BULGE,
        message=(
            f"{entity_type}（第 {index} 个实体）含 bulge 圆弧段，"
            "长度按弦长近似计算，偏差需人工核对"
        ),
        message_en=(
            f"{entity_type} (entity #{index}) contains bulge arc segments: length is "
            "approximated by the chord length; verify the deviation."
        ),
    )


def polyline_vertex_count_mismatch(index: int, declared: int, actual: int) -> WarningEntry:
    return WarningEntry(
        code=CODE_POLYLINE_VERTEX_MISMATCH,
        message=(
            f"LWPOLYLINE（第 {index} 个实体）声明顶点数 {declared}，实际解析 {actual}"
        ),
        message_en=(
            f"LWPOLYLINE (entity #{index}) declares {declared} vertices but {actual} were parsed."
        ),
    )


def polyline_vertex_skipped(detail: str) -> WarningEntry:
    return WarningEntry(
        code=CODE_POLYLINE_VERTEX_SKIPPED,
        message=detail,
        message_en=(
            "POLYLINE vertex skipped during parsing; see the Markdown quote for the detail."
        ),
    )


def insert_not_expanded(block: str) -> WarningEntry:
    return WarningEntry(
        code=CODE_INSERT_NOT_EXPANDED,
        message=f"INSERT（块引用 {block}）未展开，块内几何未计入特征与材料用量",
        message_en=(
            f"INSERT (block reference '{block}') is not expanded: its geometry is excluded "
            "from features and material usage, so the usage estimate may be too low."
        ),
    )


def unsupported_entities(counts: dict[str, int]) -> WarningEntry:
    detail = "、".join(f"{name}（{count} 个）" for name, count in sorted(counts.items()))
    detail_en = ", ".join(f"{name} x{count}" for name, count in sorted(counts.items()))
    return WarningEntry(
        code=CODE_UNSUPPORTED_ENTITIES,
        message=f"未支持实体类型 {detail} 已忽略，需人工核对",
        message_en=f"Unsupported entity types ignored ({detail_en}); verify them manually.",
    )


def header_missing_insunits() -> WarningEntry:
    return WarningEntry(
        code=CODE_HEADER_MISSING_INSUNITS,
        message="HEADER 缺少 $INSUNITS，按 mm 处理",
        message_en="HEADER has no $INSUNITS; the drawing is treated as mm.",
    )


def units_unitless() -> WarningEntry:
    return WarningEntry(
        code=CODE_UNITS_UNITLESS,
        message="$INSUNITS=0（无单位），按 mm 处理，请人工核对图纸单位",
        message_en="$INSUNITS=0 (unitless); the drawing is treated as mm, please verify the units.",
    )


def encoding_non_utf8(encoding: str, codepage: str | None) -> WarningEntry:
    source_zh = f"来自 $DWGCODEPAGE={codepage}" if codepage else "未声明 $DWGCODEPAGE"
    source_en = f"from $DWGCODEPAGE={codepage}" if codepage else "no $DWGCODEPAGE declared"
    return WarningEntry(
        code=CODE_ENCODING_NON_UTF8,
        message=(
            f"图纸不是 UTF-8 编码：按 {encoding} 解码（{source_zh}）；"
            "非 ASCII 的图层名/块名可能出现乱码，建议在 CAD 中另存为 UTF-8 DXF 后复核"
        ),
        message_en=(
            f"The drawing is not UTF-8: it was decoded as {encoding} ({source_en}). "
            "Non-ASCII layer/block names may be garbled; re-save the drawing as a UTF-8 DXF "
            "and verify."
        ),
    )


def header_missing_acadver() -> WarningEntry:
    return WarningEntry(
        code=CODE_HEADER_MISSING_ACADVER,
        message="HEADER 缺少 $ACADVER，按 R2000 兼容解析，请人工核对",
        message_en=(
            "HEADER has no $ACADVER; the drawing is parsed with R2000 compatibility, "
            "please verify."
        ),
    )


def zero_net_area_no_outer_contour(hole_area_mm2: float) -> WarningEntry:
    return WarningEntry(
        code=CODE_ZERO_NET_AREA_NO_OUTER,
        message=(
            "净材料面积为 0：未检出闭合外轮廓（闭合 LWPOLYLINE/POLYLINE）——"
            f"外轮廓面积 0.000 mm²、孔洞面积 {hole_area_mm2:.3f} mm²；"
            "板材按净面积计的用量与材料成本将为 0；型材按切割长度计量，不受净面积影响。"
            "请核对图纸外轮廓是否以 LINE 绘制、"
            "是否含未展开块引用（INSERT），或单位为 mm 之外的原始单位"
        ),
        message_en=(
            "Net material area is 0: no closed outline (closed LWPOLYLINE/POLYLINE) was found - "
            f"closed profile area 0.000 mm2, hole area {hole_area_mm2:.3f} mm2. "
            "Plate usage and material cost by net area will be 0; profile items are billed by "
            "cut length and are unaffected. Check whether the outline is drawn with LINE "
            "entities only, whether INSERT block references are unexpanded, or whether the "
            "drawing unit is not mm."
        ),
    )


def zero_net_area_holes_exceed_outer(closed_area_mm2: float, hole_area_mm2: float) -> WarningEntry:
    return WarningEntry(
        code=CODE_ZERO_NET_AREA_HOLES_EXCEED,
        message=(
            f"净材料面积为 0：孔洞面积 {hole_area_mm2:.3f} mm² ≥ 外轮廓面积 "
            f"{closed_area_mm2:.3f} mm²，"
            "板材按净面积计的用量与材料成本已按 0 计；型材按切割长度计量，不受净面积影响。"
            "请核对内孔/圆是否重复计数、外轮廓是否缺失闭合段"
        ),
        message_en=(
            "Net material area is 0: hole area "
            f"{hole_area_mm2:.3f} mm2 is greater than or equal to the closed profile area "
            f"{closed_area_mm2:.3f} mm2 for plate costing. Plate usage and material cost by net "
            "area are taken as 0; profile items are billed by cut length and are unaffected. "
            "Check for duplicated hole/circle counting or a missing closed outline segment."
        ),
    )