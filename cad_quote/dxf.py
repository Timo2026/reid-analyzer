"""ASCII DXF 读取与几何实体解析。

设计约束（见 docs/issue-1/plan.md §2.1 / §2.2）：

* 只支持 **ASCII DXF**；二进制 DXF 明确报错，不做静默兼容。
* 把 ``$INSUNITS`` 就在解析阶段换算为 **mm**，下游一律按 mm 计算，避免单位混用。
* 解析入口收敛为 :func:`read_dxf`，返回 :class:`DxfDocument`；下游只依赖
  ``doc.entities``（``Entity(type, layer, attrs)``），因此可替换为外部
  ``cad-operations-skill`` 的同签名适配实现，而不影响特征/成本/工时/报价层。
* 未展开的块引用（INSERT）与未支持实体一律进入 ``doc.warnings``（结构化告警，
  :class:`cad_quote.warnings.WarningEntry`：code + 中英文），不静默丢弃。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .warnings import (
    WarningEntry,
    degenerate_arc,
    encoding_non_utf8,
    header_missing_acadver,
    header_missing_insunits,
    insert_not_expanded,
    polyline_bulge_approximated,
    polyline_vertex_count_mismatch,
    polyline_vertex_skipped,
    units_unitless,
    unsupported_entities,
)

__all__ = ["DxfError", "Entity", "DxfDocument", "read_dxf", "SUPPORTED_VERSIONS"]

BINARY_MAGIC = b"AutoCAD Binary DXF"

#: ``$ACADVER`` → 人类可读版本标签。
SUPPORTED_VERSIONS: dict[str, str] = {
    "AC1009": "R12",
    "AC1012": "R13",
    "AC1014": "R14",
    "AC1015": "R2000",
    "AC1018": "R2004",
    "AC1021": "R2007",
    "AC1024": "R2010",
    "AC1027": "R2013",
    "AC1032": "R2018",
}

#: ``$INSUNITS`` → (单位名, 换算到 mm 的系数)。
INSUNITS: dict[int, tuple[str, float]] = {
    0: ("unitless", 1.0),
    1: ("inch", 25.4),
    2: ("feet", 304.8),
    3: ("miles", 1609344.0),
    4: ("mm", 1.0),
    5: ("cm", 10.0),
    6: ("m", 1000.0),
    7: ("km", 1_000_000.0),
    8: ("microinch", 0.0000254),
    9: ("mil", 0.0254),
    10: ("yard", 914.4),
    11: ("angstrom", 1e-7),
    12: ("nm", 1e-6),
    13: ("micron", 1e-3),
    14: ("dm", 100.0),
    15: ("dam", 10_000.0),
    16: ("hm", 100_000.0),
    17: ("gm", 1e9),
    18: ("au", 1.495978707e14),
    19: ("ly", 9.4607304725808e18),
    20: ("pc", 3.0856775814913673e19),
}

_SUPPORTED_ENTITY_TYPES = ("LINE", "CIRCLE", "ARC", "LWPOLYLINE", "POLYLINE")
_ANGLE_TOLERANCE_DEG = 1e-9
_SILENT_ENTITY_TYPES = ("SEQEND", "VERTEX", "ENDBLK", "BLOCK")


class DxfError(ValueError):
    """DXF 读取/解析失败（版本不支持、结构缺失、几何参数非法等）。"""


@dataclass
class Entity:
    """一个几何实体。

    ``attrs`` 中的坐标已按 ``$INSUNITS`` 换算为 mm：

    * ``LINE``：``start``、``end``（``(x, y)``）
    * ``CIRCLE``：``center``、``radius_mm``
    * ``ARC``：``center``、``radius_mm``、``start_angle``、``end_angle``、``sweep_deg``
    * ``LWPOLYLINE`` / ``POLYLINE``：``points``（``[(x, y), ...]``）、``closed``
    """

    index: int
    type: str
    layer: str
    attrs: dict


@dataclass
class DxfDocument:
    source: str
    acadver: str
    version: str
    units: str
    unit_scale: float
    layers: list[str] = field(default_factory=list)
    entities: list[Entity] = field(default_factory=list)
    warnings: list[WarningEntry] = field(default_factory=list)


#: ``$DWGCODEPAGE`` → Python 编解码器。DXF 的码页声明是 ASCII 字节，可在解码前直接嗅探。
_CODEPAGE_ENCODINGS: dict[str, str] = {
    "UTF-8": "utf-8",
    "ANSI_932": "shift_jis",
    "ANSI_936": "gbk",
    "ANSI_949": "cp949",
    "ANSI_950": "big5",
    "ANSI_874": "cp874",
    "ANSI_1250": "cp1250",
    "ANSI_1251": "cp1251",
    "ANSI_1252": "cp1252",
    "ANSI_1253": "cp1253",
    "ANSI_1254": "cp1254",
    "ANSI_1255": "cp1255",
    "ANSI_1256": "cp1256",
    "ANSI_1257": "cp1257",
    "ANSI_1258": "cp1258",
}

_DWGCODEPAGE_PATTERN = re.compile(
    rb"\$DWGCODEPAGE[\r\n\s]+3[\r\n\s]+([A-Za-z0-9_\-]+)"
)


def _sniff_codepage(raw: bytes) -> str | None:
    """从原始字节里读出 ``$DWGCODEPAGE``（码页声明本身是 ASCII，可在解码前读到）。"""
    match = _DWGCODEPAGE_PATTERN.search(raw)
    return match.group(1).decode("ascii", "ignore") if match else None


def _read_text(path: Path, warnings: list[WarningEntry]) -> str:
    """按显式顺序解码：UTF-8 → 声明的码页 → GBK → cp1252。

    旧实现的探测顺序是 ``("utf-8-sig", "gbk", "latin-1")``：GBK 排在单字节码页之前，
    会把 cp1252 的 ``0x92`` 吃成汉字（``OUTLINE`` → ``OUTL钇INE``）且不报错；而 latin-1
    永不抛错，使末尾的「编码无法识别」分支不可达。现在改用 cp1252 收官（它有未定义字节），
    失败分支可达；任何非 UTF-8 解码都记 ``encoding_non_utf8`` 告警，不再静默乱码。
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise DxfError(f"无法读取 DXF 文件 {path}: {exc}") from exc
    if raw.startswith(BINARY_MAGIC):
        raise DxfError(
            f"{path.name} 是二进制 DXF（{BINARY_MAGIC.decode('ascii')}），"
            "不受支持；请在 CAD 中另存为 ASCII DXF 后重试"
        )

    codepage = _sniff_codepage(raw)
    candidates: list[tuple[str, str | None]] = [("utf-8-sig", None)]
    declared = _CODEPAGE_ENCODINGS.get((codepage or "").upper(), None)
    if declared and declared not in {"utf-8"}:
        candidates.append((declared, codepage))
    for fallback in ("gbk", "cp1252"):
        if fallback not in {encoding for encoding, _ in candidates}:
            candidates.append((fallback, codepage))

    attempted: list[str] = []
    for encoding, source in candidates:
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            attempted.append(encoding)
            continue
        if source is not None or encoding not in ("utf-8-sig",):
            warnings.append(encoding_non_utf8(encoding, source))
        return text
    raise DxfError(
        f"{path.name} 文本编码无法识别（已尝试 {', '.join(attempted)}）："
        "请在 CAD 中另存为 UTF-8 或 ASCII DXF 后重试"
    )


def _iter_pairs(lines: Iterable[str]) -> Iterable[tuple[int, str]]:
    """把 DXF 的行流折成 (组码, 值) 对。"""
    iterator = iter(lines)
    line_no = 0
    for code_line in iterator:
        line_no += 1
        value_line = next(iterator, None)
        line_no += 1
        if value_line is None:
            raise DxfError(f"组码流在第 {line_no} 行截断：组码 {code_line.strip()!r} 缺少值行")
        code_text = code_line.strip()
        try:
            code = int(code_text)
        except ValueError as exc:
            raise DxfError(f"第 {line_no - 1} 行不是合法组码: {code_text!r}") from exc
        yield code, value_line.rstrip("\r\n")


def _split_sections(pairs: Sequence[tuple[int, str]]) -> dict[str, list[tuple[int, str]]]:
    sections: dict[str, list[tuple[int, str]]] = {}
    index = 0
    total = len(pairs)
    while index < total:
        code, value = pairs[index]
        if code == 0 and value.strip() == "SECTION":
            if index + 1 >= total or pairs[index + 1][0] != 2:
                raise DxfError("SECTION 缺少段名（组码 2）")
            name = pairs[index + 1][1].strip()
            index += 2
            body: list[tuple[int, str]] = []
            while index < total and not (pairs[index][0] == 0 and pairs[index][1].strip() == "ENDSEC"):
                body.append(pairs[index])
                index += 1
            sections.setdefault(name, []).extend(body)
            index += 1  # 跳过 ENDSEC
            continue
        index += 1
    return sections


def _parse_header(body: Sequence[tuple[int, str]]) -> dict[str, str]:
    header: dict[str, str] = {}
    index = 0
    total = len(body)
    while index < total:
        code, value = body[index]
        if code == 9:
            name = value.strip()
            if index + 1 < total and body[index + 1][0] != 9:
                header[name] = body[index + 1][1].strip()
                index += 2
                continue
        index += 1
    return header


def _records(body: Sequence[tuple[int, str]]) -> list[dict]:
    """把段内容折成 ``[{type, attrs}]``；``attrs`` 保留重复组码的顺序。"""
    records: list[dict] = []
    current: dict | None = None
    for code, value in body:
        if code == 0:
            if current is not None:
                records.append(current)
            current = {"type": value.strip(), "attrs": []}
        elif current is not None:
            current["attrs"].append((code, value))
    if current is not None:
        records.append(current)
    return records


def _first(attrs: Sequence[tuple[int, str]], code: int) -> str | None:
    for attr_code, value in attrs:
        if attr_code == code:
            return value.strip()
    return None


def _require_number(
    attrs: Sequence[tuple[int, str]], code: int, entity_type: str, what: str
) -> float:
    raw = _first(attrs, code)
    if raw is None or raw == "":
        raise DxfError(f"{entity_type} 缺少 {what}（组码 {code}）")
    try:
        return float(raw)
    except ValueError as exc:
        raise DxfError(f"{entity_type} 的 {what} 不是数值: {raw!r}") from exc


def _is_nonzero_number(value: str) -> bool:
    """组码值是否表示非零实数（``0`` / ``0.0`` / ``0.00`` / ``0e0`` 均视为零）。"""
    text = value.strip()
    if not text:
        return False
    try:
        return abs(float(text)) > 0.0
    except ValueError:
        return False


def _points_from_attrs(
    attrs: Sequence[tuple[int, str]], entity_type: str, scale: float
) -> list[tuple[float, float]]:
    points: list[list[float | None]] = []
    for code, value in attrs:
        if code == 10:
            try:
                points.append([float(value) * scale, None])
            except ValueError as exc:
                raise DxfError(f"{entity_type} 的 x 坐标不是数值: {value!r}") from exc
        elif code == 20 and points and points[-1][1] is None:
            try:
                points[-1][1] = float(value) * scale
            except ValueError as exc:
                raise DxfError(f"{entity_type} 的 y 坐标不是数值: {value!r}") from exc
    if not points:
        raise DxfError(f"{entity_type} 缺少顶点坐标（组码 10/20）")
    if any(y is None for _, y in points):
        raise DxfError(f"{entity_type} 存在缺少 y 坐标（组码 20）的顶点")
    return [(float(x), float(y)) for x, y in points if y is not None]


def _build_entity(
    record: dict, index: int, scale: float, warnings: list[WarningEntry]
) -> Entity | None:
    entity_type = record["type"]
    attrs = record["attrs"]
    layer = _first(attrs, 8) or "0"

    if entity_type == "LINE":
        x1 = _require_number(attrs, 10, entity_type, "起点 x")
        y1 = _require_number(attrs, 20, entity_type, "起点 y")
        x2 = _require_number(attrs, 11, entity_type, "终点 x")
        y2 = _require_number(attrs, 21, entity_type, "终点 y")
        return Entity(
            index=index,
            type=entity_type,
            layer=layer,
            attrs={
                "start": (x1 * scale, y1 * scale),
                "end": (x2 * scale, y2 * scale),
            },
        )

    if entity_type == "CIRCLE":
        cx = _require_number(attrs, 10, entity_type, "圆心 x")
        cy = _require_number(attrs, 20, entity_type, "圆心 y")
        radius = _require_number(attrs, 40, entity_type, "半径")
        if radius <= 0:
            raise DxfError(f"CIRCLE 半径必须为正数，实际 {radius}")
        return Entity(
            index=index,
            type=entity_type,
            layer=layer,
            attrs={"center": (cx * scale, cy * scale), "radius_mm": radius * scale},
        )

    if entity_type == "ARC":
        cx = _require_number(attrs, 10, entity_type, "圆心 x")
        cy = _require_number(attrs, 20, entity_type, "圆心 y")
        radius = _require_number(attrs, 40, entity_type, "半径")
        start = _require_number(attrs, 50, entity_type, "起始角")
        end = _require_number(attrs, 51, entity_type, "终止角")
        if radius <= 0:
            raise DxfError(f"ARC 半径必须为正数，实际 {radius}")
        sweep = (end - start) % 360.0
        if math.isclose(sweep, 0.0, abs_tol=_ANGLE_TOLERANCE_DEG):
            # 起止角相同 = 退化圆弧（长度 0），不得扩成 360° 整圆：
            # 否则会虚增切割长度，进而抬高切割/焊接等按米计量的工时与成本
            sweep = 0.0
            warnings.append(degenerate_arc(index, start))
        return Entity(
            index=index,
            type=entity_type,
            layer=layer,
            attrs={
                "center": (cx * scale, cy * scale),
                "radius_mm": radius * scale,
                "start_angle": start,
                "end_angle": end,
                "sweep_deg": sweep,
            },
        )

    if entity_type == "LWPOLYLINE":
        flags = _first(attrs, 70)
        closed = bool(int(float(flags)) & 1) if flags else False
        if any(code == 42 and _is_nonzero_number(value) for code, value in attrs):
            warnings.append(polyline_bulge_approximated(index, entity_type))
        points = _points_from_attrs(attrs, entity_type, scale)
        declared = _first(attrs, 90)
        if declared is not None:
            try:
                expected_count = int(float(declared))
            except ValueError:
                expected_count = len(points)
            if expected_count != len(points):
                warnings.append(
                    polyline_vertex_count_mismatch(index, expected_count, len(points))
                )
        return Entity(
            index=index,
            type=entity_type,
            layer=layer,
            attrs={"points": points, "closed": closed},
        )

    return None  # POLYLINE 由调用方按 VERTEX 子记录单独组装


def _build_polyline(
    record: dict,
    vertices: Sequence[dict],
    index: int,
    scale: float,
    warnings: list[WarningEntry],
) -> Entity:
    attrs = record["attrs"]
    layer = _first(attrs, 8) or "0"
    flags = _first(attrs, 70)
    closed = bool(int(float(flags)) & 1) if flags else False
    points: list[tuple[float, float]] = []
    for vertex in vertices:
        vertex_attrs = vertex["attrs"]
        try:
            points.append(
                (
                    _require_number(vertex_attrs, 10, "POLYLINE/VERTEX", "x") * scale,
                    _require_number(vertex_attrs, 20, "POLYLINE/VERTEX", "y") * scale,
                )
            )
        except DxfError as exc:
            warnings.append(polyline_vertex_skipped(str(exc)))
    if not points:
        raise DxfError("POLYLINE 缺少 VERTEX 顶点（组码 10/20）")
    return Entity(
        index=index,
        type="POLYLINE",
        layer=layer,
        attrs={"points": points, "closed": closed},
    )


def _collect_entities(
    body: Sequence[tuple[int, str]], scale: float, warnings: list[WarningEntry]
) -> list[Entity]:
    records = _records(body)
    entities: list[Entity] = []
    ignored: dict[str, int] = {}
    index = 0
    position = 0
    total = len(records)
    while position < total:
        record = records[position]
        entity_type = record["type"]

        if entity_type == "POLYLINE":
            position += 1
            vertices: list[dict] = []
            while position < total and records[position]["type"] == "VERTEX":
                vertices.append(records[position])
                position += 1
            if position < total and records[position]["type"] == "SEQEND":
                position += 1
            entities.append(_build_polyline(record, vertices, index, scale, warnings))
            index += 1
            continue

        if entity_type == "INSERT":
            block = _first(record["attrs"], 2) or "<未命名>"
            warnings.append(insert_not_expanded(block))
            position += 1
            continue

        if entity_type in _SILENT_ENTITY_TYPES:
            position += 1
            continue

        if entity_type in _SUPPORTED_ENTITY_TYPES:
            entity = _build_entity(record, index, scale, warnings)
            if entity is not None:
                entities.append(entity)
                index += 1
            position += 1
            continue

        ignored[entity_type] = ignored.get(entity_type, 0) + 1
        position += 1

    if ignored:
        warnings.append(unsupported_entities(ignored))

    return entities


def _resolve_units(header: dict[str, str], warnings: list[WarningEntry]) -> tuple[str, float]:
    raw = header.get("$INSUNITS")
    if raw is None or raw == "":
        warnings.append(header_missing_insunits())
        return "mm", 1.0
    try:
        code = int(float(raw))
    except ValueError as exc:
        raise DxfError(f"$INSUNITS 不是数值: {raw!r}") from exc
    if code not in INSUNITS:
        raise DxfError(f"不支持的 $INSUNITS 取值 {code}（支持: {sorted(INSUNITS)}）")
    name, scale = INSUNITS[code]
    if name == "unitless":
        warnings.append(units_unitless())
    return name, scale


def _resolve_version(header: dict[str, str], warnings: list[WarningEntry]) -> tuple[str, str]:
    raw = header.get("$ACADVER", "").strip()
    if not raw:
        warnings.append(header_missing_acadver())
        return "", "R2000"
    if raw not in SUPPORTED_VERSIONS:
        raise DxfError(
            f"不支持的 DXF 版本 {raw}（支持: "
            + ", ".join(f"{label}({code})" for code, label in SUPPORTED_VERSIONS.items())
            + "）"
        )
    return raw, SUPPORTED_VERSIONS[raw]


def read_dxf(path: str | Path) -> DxfDocument:
    """读取 ASCII DXF，返回统一按 mm 表达的 :class:`DxfDocument`。"""
    file_path = Path(path)
    warnings: list[WarningEntry] = []
    text = _read_text(file_path, warnings)
    pairs = list(_iter_pairs(text.splitlines()))
    if not pairs:
        raise DxfError(f"{file_path.name} 为空或不是 DXF 文件")

    sections = _split_sections(pairs)
    if "HEADER" not in sections:
        raise DxfError(f"{file_path.name} 缺少 HEADER 段")
    if "ENTITIES" not in sections:
        raise DxfError(f"{file_path.name} 缺少 ENTITIES 段，无法提取几何特征")

    header = _parse_header(sections["HEADER"])
    acadver, version = _resolve_version(header, warnings)
    units, scale = _resolve_units(header, warnings)

    layers: list[str] = []
    for record in _records(sections.get("TABLES", [])):
        if record["type"] == "LAYER":
            name = _first(record["attrs"], 2)
            if name:
                layers.append(name)

    entities = _collect_entities(sections["ENTITIES"], scale, warnings)
    if not entities:
        raise DxfError(f"{file_path.name} 的 ENTITIES 段未解析到任何支持实体")

    return DxfDocument(
        source=str(file_path),
        acadver=acadver,
        version=version,
        units=units,
        unit_scale=scale,
        layers=sorted(set(layers)),
        entities=entities,
        warnings=warnings,
    )