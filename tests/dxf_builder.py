"""测试与样例共用的 ASCII DXF 构造器（非测试模块，不被 discover 收集）。

只覆盖本仓库测试需要的实体子集：HEADER + TABLES(LAYER) + ENTITIES。
"""

from __future__ import annotations


def build_dxf(
    entities: list[list[str]],
    *,
    version: str = "AC1015",
    insunits: int = 4,
    layers: tuple[str, ...] = ("0", "OUTLINE", "HOLES"),
    include_header: bool = True,
    include_entities: bool = True,
    dwgcodepage: str | None = None,
) -> str:
    """把实体组码拼成一份完整的 ASCII DXF 文本；``dwgcodepage`` 声明 ``$DWGCODEPAGE``。"""
    out: list[str] = []
    if include_header:
        out += [
            "0", "SECTION",
            "2", "HEADER",
            "9", "$ACADVER", "1", version,
            "9", "$INSUNITS", "70", str(insunits),
        ]
        if dwgcodepage:
            out += ["9", "$DWGCODEPAGE", "3", dwgcodepage]
        out += ["0", "ENDSEC"]
    out += ["0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", str(len(layers))]
    for name in layers:
        out += ["0", "LAYER", "2", name, "70", "0", "62", "7", "6", "CONTINUOUS"]
    out += ["0", "ENDTAB", "0", "ENDSEC"]
    if include_entities:
        out += ["0", "SECTION", "2", "ENTITIES"]
        for entity in entities:
            out += entity
        out += ["0", "ENDSEC"]
    out += ["0", "EOF"]
    return "\n".join(out) + "\n"


def line(x1: float, y1: float, x2: float, y2: float, layer: str = "OUTLINE") -> list[str]:
    return [
        "0", "LINE", "8", layer,
        "10", str(x1), "20", str(y1), "30", "0.0",
        "11", str(x2), "21", str(y2), "31", "0.0",
    ]


def circle(cx: float, cy: float, r: float, layer: str = "HOLES") -> list[str]:
    return ["0", "CIRCLE", "8", layer, "10", str(cx), "20", str(cy), "30", "0.0", "40", str(r)]


def arc(cx: float, cy: float, r: float, start: float, end: float, layer: str = "OUTLINE") -> list[str]:
    return [
        "0", "ARC", "8", layer,
        "10", str(cx), "20", str(cy), "30", "0.0",
        "40", str(r), "50", str(start), "51", str(end),
    ]


def lwpolyline(points: list[tuple[float, float]], closed: bool, layer: str = "OUTLINE") -> list[str]:
    out = ["0", "LWPOLYLINE", "8", layer, "90", str(len(points)), "70", "1" if closed else "0"]
    for x, y in points:
        out += ["10", str(x), "20", str(y)]
    return out


def polyline(points: list[tuple[float, float]], closed: bool, layer: str = "OUTLINE") -> list[str]:
    out = ["0", "POLYLINE", "8", layer, "70", "1" if closed else "0"]
    for x, y in points:
        out += ["0", "VERTEX", "8", layer, "10", str(x), "20", str(y), "30", "0.0"]
    out += ["0", "SEQEND", "8", layer]
    return out


def insert(block_name: str, x: float = 0.0, y: float = 0.0, layer: str = "BOLTS") -> list[str]:
    return ["0", "INSERT", "8", layer, "2", block_name, "10", str(x), "20", str(y), "30", "0.0"]


def text(value: str, x: float = 0.0, y: float = 0.0, layer: str = "NOTES") -> list[str]:
    return [
        "0", "TEXT", "8", layer,
        "10", str(x), "20", str(y), "30", "0.0",
        "40", "3.5", "1", value,
    ]