"""S1-红：几何特征提取契约（cad_quote.features）。"""

from __future__ import annotations

import math
import unittest
from pathlib import Path

try:  # discover -s tests 时 tests/ 在 sys.path 上
    from dxf_builder import build_dxf, circle, line, lwpolyline
except ImportError:  # python3 -m unittest tests.test_xxx 时
    from tests.dxf_builder import build_dxf, circle, line, lwpolyline

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"
SAMPLE_BRACKET = REPO_ROOT / "examples" / "sample_bracket.dxf"

TAU = 2.0 * math.pi


class ExtractFeaturesTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        self.doc = read_dxf(SAMPLE_PLATE)
        self.features = extract_features(self.doc)

    def test_entity_counts(self) -> None:
        self.assertEqual(self.features.counts, {"CIRCLE": 4, "LWPOLYLINE": 1})

    def test_plate_perimeter_and_area(self) -> None:
        self.assertAlmostEqual(self.features.closed_area_mm2, 300.0 * 200.0)
        poly = next(e for e in self.features.entities if e.type == "LWPOLYLINE")
        self.assertAlmostEqual(poly.length_mm, 2 * (300.0 + 200.0))
        self.assertAlmostEqual(poly.area_mm2, 60000.0)

    def test_circle_length_and_area(self) -> None:
        circles = [e for e in self.features.entities if e.type == "CIRCLE"]
        self.assertEqual(len(circles), 4)
        for item in circles:
            self.assertAlmostEqual(item.length_mm, TAU * 6.0)
            self.assertAlmostEqual(item.area_mm2, math.pi * 36.0)
        self.assertAlmostEqual(self.features.hole_area_mm2, 4 * math.pi * 36.0)

    def test_cut_length_is_sum_of_all_entity_lengths(self) -> None:
        expected = 1000.0 + 4 * TAU * 6.0
        self.assertAlmostEqual(self.features.cut_length_mm, expected)
        self.assertAlmostEqual(
            self.features.cut_length_mm,
            sum(e.length_mm for e in self.features.entities),
        )

    def test_net_material_area_subtracts_holes(self) -> None:
        self.assertAlmostEqual(self.features.net_material_area_mm2, 60000.0 - 4 * math.pi * 36.0)

    def test_bbox(self) -> None:
        self.assertEqual(len(self.features.bbox_mm), 4)
        minx, miny, maxx, maxy = self.features.bbox_mm
        self.assertAlmostEqual(minx, 0.0)
        self.assertAlmostEqual(miny, 0.0)
        self.assertAlmostEqual(maxx, 300.0)
        self.assertAlmostEqual(maxy, 200.0)

    def test_arc_length_and_open_polyline_has_no_area(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(read_dxf(SAMPLE_BRACKET))
        arc = next(e for e in features.entities if e.type == "ARC")
        self.assertAlmostEqual(arc.length_mm, math.pi * 60.0)
        self.assertAlmostEqual(arc.area_mm2, 0.0)
        open_poly = next(
            e for e in features.entities if e.type == "LWPOLYLINE" and not e.closed
        )
        self.assertAlmostEqual(open_poly.length_mm, 40.0)
        self.assertAlmostEqual(open_poly.area_mm2, 0.0)
        closed_poly = next(e for e in features.entities if e.type == "LWPOLYLINE" and e.closed)
        self.assertAlmostEqual(closed_poly.length_mm, 80.0)
        self.assertAlmostEqual(closed_poly.area_mm2, 400.0)

    def test_bracket_totals(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(read_dxf(SAMPLE_BRACKET))
        expected_cut = 120.0 + 80.0 + math.pi * 60.0 + 40.0 + 80.0 + TAU * 10.0
        self.assertAlmostEqual(features.cut_length_mm, expected_cut)
        self.assertAlmostEqual(features.closed_area_mm2, 400.0)
        self.assertAlmostEqual(features.hole_area_mm2, math.pi * 100.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 400.0 - math.pi * 100.0)
        self.assertEqual(features.counts, {"ARC": 1, "CIRCLE": 1, "LINE": 2, "LWPOLYLINE": 2})

    def test_warnings_are_propagated(self) -> None:
        self.assertTrue(any("INSERT" in w for w in self.features.warnings) is False)
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(read_dxf(SAMPLE_BRACKET))
        self.assertTrue(any("INSERT" in w for w in features.warnings))

    def test_units_are_scaled_to_mm(self) -> None:
        import tempfile

        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        path = Path(
            tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False, encoding="utf-8").name
        )
        path.write_text(
            build_dxf(
                [
                    line(0, 0, 1, 0),
                    lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], closed=True),
                    circle(1, 0.5, 0.5),
                ],
                insunits=1,
            ),
            encoding="utf-8",
        )
        features = extract_features(read_dxf(path))
        self.assertAlmostEqual(features.cut_length_mm, 25.4 + 6 * 25.4 + TAU * 12.7)
        self.assertAlmostEqual(features.closed_area_mm2, 2 * 25.4 * 25.4)

    def test_as_dict_is_json_serialisable_and_stable(self) -> None:
        import json

        payload = self.features.as_dict()
        json.dumps(payload, ensure_ascii=False)
        self.assertEqual(payload["counts"], {"CIRCLE": 4, "LWPOLYLINE": 1})
        self.assertIn("net_material_area_mm2", payload)
        self.assertIn("cut_length_mm", payload)

    def test_roundtrip_from_dict(self) -> None:
        from cad_quote.features import FeatureSummary

        restored = FeatureSummary.from_dict(self.features.as_dict())
        self.assertAlmostEqual(restored.cut_length_mm, self.features.cut_length_mm)
        self.assertEqual(restored.counts, self.features.counts)
        self.assertAlmostEqual(restored.net_material_area_mm2, self.features.net_material_area_mm2)


def _write_dxf(entities: list[list[str]], **kwargs) -> Path:
    import tempfile

    path = Path(tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False, encoding="utf-8").name)
    path.write_text(build_dxf(entities, **kwargs), encoding="utf-8")
    return path


class ContourNestingTest(unittest.TestCase):
    """R1：闭合轮廓按嵌套关系区分外轮廓 / 内孔（内孔不得计为材料面积）。"""

    def test_nested_closed_polyline_is_a_hole(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], closed=True),
                        lwpolyline([(40, 40), (60, 40), (60, 60), (40, 60)], closed=True),
                    ]
                )
            )
        )
        # 外轮廓 100×100 计材料面积，内部 20×20 计内孔（不累加）
        self.assertAlmostEqual(features.closed_area_mm2, 10000.0)
        self.assertAlmostEqual(features.inner_contour_area_mm2, 400.0)
        self.assertAlmostEqual(features.hole_area_mm2, 400.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 9600.0)
        roles = {entity.index: entity.contour_role for entity in features.entities}
        self.assertEqual(roles, {0: "outer", 1: "inner"})

    def test_island_inside_hole_counts_as_material(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], closed=True),
                        lwpolyline([(10, 10), (50, 10), (50, 50), (10, 50)], closed=True),
                        lwpolyline([(20, 20), (30, 20), (30, 30), (20, 30)], closed=True),
                    ]
                )
            )
        )
        # 奇偶规则：外轮廓 10000 + 岛 100；内孔 1600
        self.assertAlmostEqual(features.closed_area_mm2, 10100.0)
        self.assertAlmostEqual(features.inner_contour_area_mm2, 1600.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 10100.0 - 1600.0)
        roles = [entity.contour_role for entity in features.entities]
        self.assertEqual(roles, ["outer", "inner", "outer"])

    def test_circle_inside_hole_is_material_island_not_double_deducted(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], closed=True),
                        lwpolyline([(10, 10), (50, 10), (50, 50), (10, 50)], closed=True),
                        circle(30, 30, 5),
                    ]
                )
            )
        )
        # 奇偶规则：外轮廓 10000 + 内孔内圆（岛）π·5²；内孔 1600
        island_area = math.pi * 25.0
        self.assertAlmostEqual(features.closed_area_mm2, 10000.0 + island_area)
        self.assertAlmostEqual(features.inner_contour_area_mm2, 1600.0)
        self.assertAlmostEqual(features.hole_area_mm2, 1600.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 10000.0 + island_area - 1600.0)

    def test_side_by_side_contours_are_all_outer(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], closed=True),
                        lwpolyline([(50, 50), (60, 50), (60, 60), (50, 60)], closed=True),
                    ]
                )
            )
        )
        self.assertAlmostEqual(features.closed_area_mm2, 200.0)
        self.assertAlmostEqual(features.inner_contour_area_mm2, 0.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 200.0)

    def test_circle_inside_outer_contour_is_a_hole(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], closed=True),
                        circle(50, 50, 10),
                    ]
                )
            )
        )
        self.assertAlmostEqual(features.closed_area_mm2, 10000.0)
        self.assertAlmostEqual(features.hole_area_mm2, math.pi * 100.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 10000.0 - math.pi * 100.0)
        self.assertFalse(any("净材料面积" in warning for warning in features.warnings))


class ZeroNetAreaWarningTest(unittest.TestCase):
    """R1：净材料面积为 0 时必须告警（不得静默出 0 材料成本）。"""

    def test_line_outline_with_circle_holes_warns(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        line(0, 0, 100, 0),
                        line(100, 0, 100, 100),
                        line(100, 100, 0, 100),
                        line(0, 100, 0, 0),
                        circle(30, 30, 5),
                        circle(70, 70, 5),
                    ]
                )
            )
        )
        self.assertAlmostEqual(features.closed_area_mm2, 0.0)
        self.assertAlmostEqual(features.net_material_area_mm2, 0.0)
        self.assertTrue(
            any("净材料面积" in warning for warning in features.warnings),
            features.warnings,
        )

    def test_zero_net_warning_distinguishes_profile_from_plate(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        line(0, 0, 100, 0),
                        line(100, 0, 100, 100),
                        line(100, 100, 0, 100),
                        line(0, 100, 0, 0),
                        circle(30, 30, 5),
                    ]
                )
            )
        )
        joined = " ".join(features.warnings)
        # 板材按净面积计，型材按切割长度计：告警需同时交代，避免型材被误称「材料成本按 0 计」
        self.assertIn("型材", joined)
        self.assertIn("净面积", joined)

    def test_hole_bigger_than_contour_warns(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        features = extract_features(
            read_dxf(
                _write_dxf(
                    [
                        lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], closed=True),
                        circle(5, 5, 50),
                    ]
                )
            )
        )
        self.assertAlmostEqual(features.net_material_area_mm2, 0.0)
        self.assertTrue(
            any("净材料面积" in warning for warning in features.warnings),
            features.warnings,
        )

    def test_warning_survives_dict_roundtrip(self) -> None:
        from cad_quote.dxf import read_dxf
        from cad_quote.features import FeatureSummary, extract_features

        features = extract_features(
            read_dxf(_write_dxf([line(0, 0, 10, 0), line(10, 0, 10, 10)]))
        )
        restored = FeatureSummary.from_dict(features.as_dict())
        self.assertAlmostEqual(restored.net_material_area_mm2, 0.0)
        self.assertTrue(any("净材料面积" in warning for warning in restored.warnings))
        self.assertAlmostEqual(restored.inner_contour_area_mm2, 0.0)


if __name__ == "__main__":
    unittest.main()