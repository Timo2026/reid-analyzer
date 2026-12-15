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


if __name__ == "__main__":
    unittest.main()