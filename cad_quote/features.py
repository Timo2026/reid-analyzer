"""几何特征提取：实体计数、长度、面积、包围盒与净材料面积。

口径（写入报价单 notes，供人工核对）：

* ``cut_length_mm`` = 所有实体长度之和（线段长、弧长、圆周、多段线折线长；闭合多段线含闭合边）
* ``closed_area_mm2`` = **外轮廓**（按嵌套关系判定的偶数层闭合轮廓）面积之和
* ``inner_contour_area_mm2`` = 内孔闭合轮廓（奇数层闭合轮廓）面积之和
* ``hole_area_mm2`` = 圆面积之和 + 内孔闭合轮廓面积
* ``net_material_area_mm2`` = ``closed_area_mm2 - hole_area_mm2``（下限 0；被夹到 0 时输出 warning）

嵌套规则（奇偶规则）：一条闭合轮廓被另一条面积更大的闭合轮廓包含时，其嵌套深度 +1；
深度为偶数视为外轮廓（材料面积），深度为奇数视为内孔（扣减）。这样「外轮廓 + 内孔」
不会把内孔重复累加成材料，"通孔内的小岛"仍计为材料。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable

from .dxf import DxfDocument, Entity
from .warnings import (
    WarningEntry,
    zero_net_area_holes_exceed_outer,
    zero_net_area_no_outer_contour,
)

__all__ = ["EntityFeature", "FeatureSummary", "extract_features"]

CONTOUR_ROLE_OUTER = "outer"
CONTOUR_ROLE_INNER = "inner"

# 包含关系判定的几何容差（mm）：点落在边界容差内即视为在轮廓内
_INSIDE_TOLERANCE_MM = 1e-9


@dataclass(frozen=True)
class EntityFeature:
    index: int
    type: str
    layer: str
    length_mm: float
    area_mm2: float
    closed: bool = False
    point_count: int = 0
    contour_role: str = ""

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "type": self.type,
            "layer": self.layer,
            "length_mm": self.length_mm,
            "area_mm2": self.area_mm2,
            "closed": self.closed,
            "point_count": self.point_count,
            "contour_role": self.contour_role,
            "unit": "mm",
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "EntityFeature":
        return cls(
            index=int(payload["index"]),
            type=str(payload["type"]),
            layer=str(payload.get("layer", "0")),
            length_mm=float(payload.get("length_mm", 0.0)),
            area_mm2=float(payload.get("area_mm2", 0.0)),
            closed=bool(payload.get("closed", False)),
            point_count=int(payload.get("point_count", 0)),
            contour_role=str(payload.get("contour_role", "")),
        )


@dataclass
class FeatureSummary:
    counts: dict[str, int] = field(default_factory=dict)
    entities: list[EntityFeature] = field(default_factory=list)
    cut_length_mm: float = 0.0
    closed_area_mm2: float = 0.0
    hole_area_mm2: float = 0.0
    inner_contour_area_mm2: float = 0.0
    net_material_area_mm2: float = 0.0
    bbox_mm: list[float] | None = None
    warnings: list[WarningEntry] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "counts": dict(sorted(self.counts.items())),
            "entities": [entity.as_dict() for entity in self.entities],
            "cut_length_mm": self.cut_length_mm,
            "closed_area_mm2": self.closed_area_mm2,
            "hole_area_mm2": self.hole_area_mm2,
            "inner_contour_area_mm2": self.inner_contour_area_mm2,
            "net_material_area_mm2": self.net_material_area_mm2,
            "bbox_mm": list(self.bbox_mm) if self.bbox_mm else None,
            "warnings": [warning.as_dict() for warning in self.warnings],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "FeatureSummary":
        bbox = payload.get("bbox_mm")
        return cls(
            counts={str(key): int(value) for key, value in (payload.get("counts") or {}).items()},
            entities=[EntityFeature.from_dict(item) for item in payload.get("entities") or []],
            cut_length_mm=float(payload.get("cut_length_mm", 0.0)),
            closed_area_mm2=float(payload.get("closed_area_mm2", 0.0)),
            hole_area_mm2=float(payload.get("hole_area_mm2", 0.0)),
            inner_contour_area_mm2=float(payload.get("inner_contour_area_mm2", 0.0)),
            net_material_area_mm2=float(payload.get("net_material_area_mm2", 0.0)),
            bbox_mm=[float(value) for value in bbox] if bbox else None,
            warnings=[
                WarningEntry.from_payload(item) for item in payload.get("warnings") or []
            ],
        )


def _distance(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    return math.hypot(p2[0] - p1[0], p2[1] - p1[1])


def _polyline_length(points: list[tuple[float, float]], closed: bool) -> float:
    if len(points) < 2:
        return 0.0
    length = sum(_distance(points[i], points[i + 1]) for i in range(len(points) - 1))
    if closed:
        length += _distance(points[-1], points[0])
    return length


def _polygon_area(points: list[tuple[float, float]]) -> float:
    """鞋带公式；开放多段线（顶点不足/不闭合）不参与面积计算。"""
    if len(points) < 3:
        return 0.0
    total = 0.0
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _arc_points(entity: Entity, samples: int = 32) -> Iterable[tuple[float, float]]:
    cx, cy = entity.attrs["center"]
    radius = entity.attrs["radius_mm"]
    start = entity.attrs["start_angle"]
    sweep = entity.attrs["sweep_deg"]
    for step in range(samples + 1):
        angle = math.radians(start + sweep * step / samples)
        yield (cx + radius * math.cos(angle), cy + radius * math.sin(angle))


def _entity_bbox_points(entity: Entity) -> list[tuple[float, float]]:
    if entity.type == "LINE":
        return [entity.attrs["start"], entity.attrs["end"]]
    if entity.type == "CIRCLE":
        cx, cy = entity.attrs["center"]
        radius = entity.attrs["radius_mm"]
        return [(cx - radius, cy - radius), (cx + radius, cy + radius)]
    if entity.type == "ARC":
        return list(_arc_points(entity))
    if entity.type in ("LWPOLYLINE", "POLYLINE"):
        return list(entity.attrs["points"])
    return []


@dataclass(frozen=True)
class _Contour:
    """闭合轮廓：点集 + 面积 + 预先算好的包围盒。

    包围盒只算一次：包含判定是 O(轮廓数 × 圆数) 的两两比较，每次比较都重算包围盒
    会让复杂度乘上顶点数（整改前 1000 实体实测 1.07 s，整改后 0.05 s）。
    """

    index: int
    points: list[tuple[float, float]]
    area: float
    bbox: tuple[float, float, float, float]


def _circle_contains_bbox(
    center: tuple[float, float], radius: float, bbox: tuple[float, float, float, float]
) -> bool:
    """O(1) 预筛：圆的包围盒是否落在轮廓包围盒内（不成立则不可能是包含关系）。"""
    minx, miny, maxx, maxy = bbox
    cx, cy = center
    return (
        cx - radius >= minx - _INSIDE_TOLERANCE_MM
        and cy - radius >= miny - _INSIDE_TOLERANCE_MM
        and cx + radius <= maxx + _INSIDE_TOLERANCE_MM
        and cy + radius <= maxy + _INSIDE_TOLERANCE_MM
    )


def _circle_inside_contour(entity: Entity, contour: _Contour) -> bool:
    """精确判定圆是否整体落在闭合轮廓内。

    判据：圆心在轮廓内（:func:`_point_in_polygon`）**且**圆心到轮廓任一边的距离
    不小于半径。两条成立即可保证整圆在轮廓内，且是精确判定（O(顶点数) 一次），
    不需要把圆采样成 64 边形再逐点判定——采样会把「圆周在采样点之间探出轮廓」的
    情形误判为包含（实测 1.1 mm 缺口可被 64 点采样漏过）。
    """
    center = entity.attrs["center"]
    radius = float(entity.attrs["radius_mm"])
    if not _circle_contains_bbox(center, radius, contour.bbox):
        return False
    points = contour.points
    if not _point_in_polygon(center, points):
        return False
    count = len(points)
    min_distance = min(
        _point_segment_distance(center, points[position], points[(position + 1) % count])
        for position in range(count)
    )
    return min_distance >= radius - _INSIDE_TOLERANCE_MM


def _circle_is_material_island(entity: Entity, contours: list[_Contour]) -> bool:
    """判断圆是否为「内孔内的材料岛」。

    圆仍按孔洞处理，除非它被**偶数个（且至少一个）**闭合轮廓包含：例如
    「外轮廓 + 内孔轮廓 + 圆孔」中的圆位于内孔之内，按奇偶规则应是材料岛，
    不得再从孔洞面积里重复扣减。
    """
    if not contours:
        return False
    containing = sum(1 for contour in contours if _circle_inside_contour(entity, contour))
    return containing >= 2 and containing % 2 == 0


def _polygon_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _point_segment_distance(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    px, py = point
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return _distance(point, start)
    t = ((px - ax) * dx + (py - ay) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_in_polygon(
    point: tuple[float, float], polygon: list[tuple[float, float]]
) -> bool:
    """射线法判定点是否在多边形内；落在边界的点同样视为“在内部”。"""
    x, y = point
    count = len(polygon)
    for index in range(count):
        if _point_segment_distance(point, polygon[index], polygon[(index + 1) % count]) <= (
            _INSIDE_TOLERANCE_MM
        ):
            return True
    inside = False
    for index in range(count):
        x1, y1 = polygon[index]
        x2, y2 = polygon[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            cross_x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if cross_x > x:
                inside = not inside
    return inside


def _polygon_contains(outer: _Contour, inner: _Contour) -> bool:
    """``inner`` 是否整体落在 ``outer`` 内（先比包围盒，再逐顶点判定，均不区分方向）。"""
    ominx, ominy, omaxx, omaxy = outer.bbox
    iminx, iminy, imaxx, imaxy = inner.bbox
    if (
        iminx < ominx - _INSIDE_TOLERANCE_MM
        or iminy < ominy - _INSIDE_TOLERANCE_MM
        or imaxx > omaxx + _INSIDE_TOLERANCE_MM
        or imaxy > omaxy + _INSIDE_TOLERANCE_MM
    ):
        return False
    return all(_point_in_polygon(vertex, outer.points) for vertex in inner.points)


def _classify_closed_contours(contours: list[_Contour]) -> dict[int, str]:
    """按奇偶规则标注闭合轮廓角色：偶数层 = 外轮廓，奇数层 = 内孔。"""
    roles: dict[int, str] = {}
    for contour in contours:
        depth = 0
        for other in contours:
            if other.index == contour.index or other.area <= contour.area:
                continue
            if _polygon_contains(other, contour):
                depth += 1
        roles[contour.index] = CONTOUR_ROLE_OUTER if depth % 2 == 0 else CONTOUR_ROLE_INNER
    return roles


def _closed_contours(entities: Iterable[Entity]) -> list[_Contour]:
    contours: list[_Contour] = []
    for entity in entities:
        if entity.type not in ("LWPOLYLINE", "POLYLINE"):
            continue
        if not entity.attrs.get("closed", False):
            continue
        points = list(entity.attrs["points"])
        if len(points) < 3:
            continue
        area = _polygon_area(points)
        if area <= 0.0:
            continue
        contours.append(
            _Contour(index=entity.index, points=points, area=area, bbox=_polygon_bbox(points))
        )
    return contours


def _entity_feature(entity: Entity) -> EntityFeature:
    if entity.type == "LINE":
        start = entity.attrs["start"]
        end = entity.attrs["end"]
        return EntityFeature(
            index=entity.index,
            type=entity.type,
            layer=entity.layer,
            length_mm=_distance(start, end),
            area_mm2=0.0,
            closed=False,
            point_count=2,
        )

    if entity.type == "CIRCLE":
        radius = entity.attrs["radius_mm"]
        return EntityFeature(
            index=entity.index,
            type=entity.type,
            layer=entity.layer,
            length_mm=2.0 * math.pi * radius,
            area_mm2=math.pi * radius * radius,
            closed=True,
            point_count=0,
        )

    if entity.type == "ARC":
        radius = entity.attrs["radius_mm"]
        sweep = entity.attrs["sweep_deg"]
        return EntityFeature(
            index=entity.index,
            type=entity.type,
            layer=entity.layer,
            length_mm=radius * math.radians(sweep),
            area_mm2=0.0,
            closed=False,
            point_count=0,
        )

    points = list(entity.attrs["points"])
    closed = bool(entity.attrs.get("closed", False))
    return EntityFeature(
        index=entity.index,
        type=entity.type,
        layer=entity.layer,
        length_mm=_polyline_length(points, closed),
        area_mm2=_polygon_area(points) if closed else 0.0,
        closed=closed,
        point_count=len(points),
    )


def extract_features(doc: DxfDocument) -> FeatureSummary:
    """把 :class:`DxfDocument` 折成可核对的特征清单与派生量。"""
    features = [_entity_feature(entity) for entity in doc.entities]

    contours = _closed_contours(doc.entities)
    roles = _classify_closed_contours(contours)
    island_circle_indexes: set[int] = set()
    if contours:
        for entity in doc.entities:
            if entity.type == "CIRCLE" and _circle_is_material_island(entity, contours):
                island_circle_indexes.add(entity.index)
                roles[entity.index] = CONTOUR_ROLE_OUTER
    if roles:
        features = [
            replace(feature, contour_role=roles[feature.index])
            if feature.index in roles
            else feature
            for feature in features
        ]

    counts: dict[str, int] = {}
    for feature in features:
        counts[feature.type] = counts.get(feature.type, 0) + 1

    cut_length = sum(feature.length_mm for feature in features)
    closed_area = sum(
        contour.area
        for contour in contours
        if roles.get(contour.index) == CONTOUR_ROLE_OUTER
    )
    # 内孔内的圆按奇偶规则是材料岛：计入材料面积，不再从孔洞面积重复扣减
    island_circle_area = sum(
        feature.area_mm2
        for feature in features
        if feature.type == "CIRCLE" and feature.index in island_circle_indexes
    )
    closed_area += island_circle_area
    inner_contour_area = sum(
        contour.area
        for contour in contours
        if roles.get(contour.index) == CONTOUR_ROLE_INNER
    )
    hole_area = (
        sum(
            feature.area_mm2
            for feature in features
            if feature.type == "CIRCLE" and feature.index not in island_circle_indexes
        )
        + inner_contour_area
    )

    warnings = list(doc.warnings)
    net_area = closed_area - hole_area
    if net_area <= 0.0:
        warnings.append(_zero_net_area_warning(closed_area, hole_area))
        net_area = 0.0

    bbox_points: list[tuple[float, float]] = []
    for entity in doc.entities:
        bbox_points.extend(_entity_bbox_points(entity))
    bbox = None
    if bbox_points:
        xs = [point[0] for point in bbox_points]
        ys = [point[1] for point in bbox_points]
        bbox = [min(xs), min(ys), max(xs), max(ys)]

    return FeatureSummary(
        counts=dict(sorted(counts.items())),
        entities=features,
        cut_length_mm=cut_length,
        closed_area_mm2=closed_area,
        hole_area_mm2=hole_area,
        inner_contour_area_mm2=inner_contour_area,
        net_material_area_mm2=net_area,
        bbox_mm=bbox,
        warnings=warnings,
    )


def _zero_net_area_warning(closed_area: float, hole_area: float) -> WarningEntry:
    if closed_area <= 0.0:
        return zero_net_area_no_outer_contour(hole_area)
    return zero_net_area_holes_exceed_outer(closed_area, hole_area)