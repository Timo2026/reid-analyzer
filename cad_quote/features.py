"""几何特征提取：实体计数、长度、面积、包围盒与净材料面积。

口径（写入报价单 notes，供人工核对）：

* ``cut_length_mm`` = 所有实体长度之和（线段长、弧长、圆周、多段线折线长；闭合多段线含闭合边）
* ``closed_area_mm2`` = 闭合多段线面积之和（鞋带公式）
* ``hole_area_mm2`` = 圆面积之和（按“圆为孔”假设）
* ``net_material_area_mm2`` = ``max(closed_area_mm2 - hole_area_mm2, 0)``
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

from .dxf import DxfDocument, Entity

__all__ = ["EntityFeature", "FeatureSummary", "extract_features"]


@dataclass(frozen=True)
class EntityFeature:
    index: int
    type: str
    layer: str
    length_mm: float
    area_mm2: float
    closed: bool = False
    point_count: int = 0

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "type": self.type,
            "layer": self.layer,
            "length_mm": self.length_mm,
            "area_mm2": self.area_mm2,
            "closed": self.closed,
            "point_count": self.point_count,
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
        )


@dataclass
class FeatureSummary:
    counts: dict[str, int] = field(default_factory=dict)
    entities: list[EntityFeature] = field(default_factory=list)
    cut_length_mm: float = 0.0
    closed_area_mm2: float = 0.0
    hole_area_mm2: float = 0.0
    net_material_area_mm2: float = 0.0
    bbox_mm: list[float] | None = None
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "counts": dict(sorted(self.counts.items())),
            "entities": [entity.as_dict() for entity in self.entities],
            "cut_length_mm": self.cut_length_mm,
            "closed_area_mm2": self.closed_area_mm2,
            "hole_area_mm2": self.hole_area_mm2,
            "net_material_area_mm2": self.net_material_area_mm2,
            "bbox_mm": list(self.bbox_mm) if self.bbox_mm else None,
            "warnings": list(self.warnings),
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
            net_material_area_mm2=float(payload.get("net_material_area_mm2", 0.0)),
            bbox_mm=[float(value) for value in bbox] if bbox else None,
            warnings=[str(item) for item in payload.get("warnings") or []],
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

    counts: dict[str, int] = {}
    for feature in features:
        counts[feature.type] = counts.get(feature.type, 0) + 1

    cut_length = sum(feature.length_mm for feature in features)
    closed_area = sum(
        feature.area_mm2
        for feature in features
        if feature.closed and feature.type in ("LWPOLYLINE", "POLYLINE")
    )
    hole_area = sum(feature.area_mm2 for feature in features if feature.type == "CIRCLE")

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
        net_material_area_mm2=max(closed_area - hole_area, 0.0),
        bbox_mm=bbox,
        warnings=list(doc.warnings),
    )