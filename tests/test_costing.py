"""S2-红：材料成本计算契约（cad_quote.costing）。"""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MATERIALS = REPO_ROOT / "config" / "materials.json"
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"


def _plate_features():
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features

    return extract_features(read_dxf(SAMPLE_PLATE))


class LoadMaterialsTest(unittest.TestCase):
    def test_loads_config_indexed_by_id(self) -> None:
        from cad_quote.costing import load_materials

        materials = load_materials(MATERIALS)
        self.assertIn("Q235B-3.0", materials)
        spec = materials["Q235B-3.0"]
        self.assertEqual(spec.form, "plate")
        self.assertAlmostEqual(spec.unit_price, 5.2)
        self.assertAlmostEqual(spec.thickness_mm, 3.0)

    def test_provenance_points_at_config_key(self) -> None:
        from cad_quote.costing import load_materials

        spec = load_materials(MATERIALS)["Q235B-3.0"]
        self.assertIn("materials.json", spec.provenance)
        self.assertIn("Q235B-3.0", spec.provenance)

    def test_config_currency_is_read_into_spec(self) -> None:
        from cad_quote.costing import load_materials

        spec = load_materials(MATERIALS)["Q235B-3.0"]
        self.assertEqual(spec.currency, "CNY")

    def test_unknown_material_raises(self) -> None:
        from cad_quote.costing import ConfigError, load_materials

        bad = Path(tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8").name)
        bad.write_text(
            json.dumps({"materials": [{"id": "X-1", "name": "x", "form": "plate",
                                       "unit_price": 1.0, "density_kg_per_m3": 1000.0,
                                       "thickness_mm": 1.0}]}),
            encoding="utf-8",
        )
        with self.assertRaises(ConfigError) as ctx:
            load_materials(bad, required=("Q235B-3.0",))
        self.assertIn("Q235B-3.0", str(ctx.exception))

    def test_missing_file_raises(self) -> None:
        from cad_quote.costing import ConfigError, load_materials

        with self.assertRaises(ConfigError):
            load_materials(REPO_ROOT / "config" / "nope.json")

    def test_plate_without_thickness_is_rejected(self) -> None:
        from cad_quote.costing import ConfigError, load_materials

        bad = Path(tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8").name)
        bad.write_text(
            json.dumps({"materials": [{"id": "P-1", "name": "p", "form": "plate",
                                       "unit_price": 1.0, "density_kg_per_m3": 7850.0}]}),
            encoding="utf-8",
        )
        with self.assertRaises(ConfigError) as ctx:
            load_materials(bad)
        self.assertIn("thickness_mm", str(ctx.exception))


class ComputeMaterialCostTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.costing import load_materials

        self.features = _plate_features()
        self.materials = load_materials(MATERIALS)

    def test_plate_usage_follows_formula(self) -> None:
        from cad_quote.costing import compute_material_cost

        spec = self.materials["Q235B-3.0"]
        line = compute_material_cost(self.features, spec, scrap_rate=0.15)
        net_area_m2 = self.features.net_material_area_mm2 / 1_000_000.0
        expected_usage = net_area_m2 * (spec.thickness_mm / 1000.0) * spec.density_kg_per_m3 * 1.15
        self.assertAlmostEqual(line["usage_quantity"], expected_usage, places=9)
        self.assertAlmostEqual(line["amount"], expected_usage * spec.unit_price, places=9)
        self.assertEqual(line["usage_unit"], "kg")
        self.assertAlmostEqual(line["scrap_rate"], 0.15)

    def test_line_is_traceable(self) -> None:
        from cad_quote.costing import compute_material_cost

        line = compute_material_cost(self.features, self.materials["Q235B-3.0"], scrap_rate=0.15)
        self.assertIn("净面积", line["formula"])
        self.assertIn("密度", line["formula"])
        self.assertIn("损耗", line["formula"])
        self.assertIn(str(self.materials["Q235B-3.0"].thickness_mm), line["formula"])
        self.assertEqual(line["material_id"], "Q235B-3.0")
        self.assertIn("materials[Q235B-3.0].unit_price", line["provenance"])

    def test_scrap_rate_increases_usage(self) -> None:
        from cad_quote.costing import compute_material_cost

        spec = self.materials["Q235B-6.0"]
        without_scrap = compute_material_cost(self.features, spec, scrap_rate=0.0)
        with_scrap = compute_material_cost(self.features, spec, scrap_rate=0.2)
        self.assertAlmostEqual(
            with_scrap["usage_quantity"], without_scrap["usage_quantity"] * 1.2, places=9
        )

    def test_thicker_plate_costs_more(self) -> None:
        from cad_quote.costing import compute_material_cost

        thin = compute_material_cost(self.features, self.materials["Q235B-3.0"], scrap_rate=0.15)
        thick = compute_material_cost(self.features, self.materials["Q235B-6.0"], scrap_rate=0.15)
        self.assertAlmostEqual(thick["amount"], thin["amount"] * 2.0, places=6)

    def test_profile_usage_uses_cut_length(self) -> None:
        from cad_quote.costing import compute_material_cost

        spec = self.materials["Q235B-SHS40x40x2"]
        line = compute_material_cost(self.features, spec, scrap_rate=0.1)
        length_m = self.features.cut_length_mm / 1000.0
        expected_usage = length_m * spec.linear_density_kg_per_m * 1.1
        self.assertAlmostEqual(line["usage_quantity"], expected_usage, places=9)
        self.assertIn("切割长度", line["formula"])
        self.assertIn("线密度", line["formula"])

    def test_explicit_currency_flows_into_row_and_formula(self) -> None:
        from dataclasses import replace

        from cad_quote.costing import compute_material_cost

        usd_spec = replace(self.materials["Q235B-3.0"], currency="USD")
        line = compute_material_cost(self.features, usd_spec, scrap_rate=0.15, currency="USD")
        self.assertEqual(line["currency"], "USD")
        self.assertIn("USD", line["formula"])
        self.assertNotIn("CNY", line["formula"])

    def test_currency_defaults_to_material_config(self) -> None:
        """Nit-4：币种回落必须与 docstring 一致 —— 缺省取材料单价所在币种（materials.json#currency）。"""
        from cad_quote.costing import compute_material_cost

        line = compute_material_cost(self.features, self.materials["Q235B-3.0"])
        self.assertEqual(line["currency"], self.materials["Q235B-3.0"].currency)
        self.assertIn("materials.json#currency", line["currency_provenance"])

    def test_policy_currency_does_not_relabel_row(self) -> None:
        """Nit-4：报价级配置币种不得覆盖「单价所在币种」，二者不一致由报价层 fail-closed。"""
        import tempfile
        from pathlib import Path

        from cad_quote.costing import compute_material_cost
        from cad_quote.policy import load_policy

        path = Path(tempfile.mkdtemp()) / "policy_usd.json"
        path.write_text(
            json.dumps({"scrap_rate": 0.15, "tax_rate": 0.13, "currency": "USD", "part_count": 1.0}),
            encoding="utf-8",
        )
        line = compute_material_cost(
            self.features, self.materials["Q235B-3.0"], policy=load_policy(path)
        )
        self.assertEqual(line["currency"], "CNY")
        self.assertIn("CNY", line["formula"])

    def test_explicit_currency_mismatch_raises(self) -> None:
        from cad_quote.costing import ConfigError, compute_material_cost

        with self.assertRaises(ConfigError) as ctx:
            compute_material_cost(self.features, self.materials["Q235B-3.0"], currency="USD")
        self.assertIn("USD", str(ctx.exception))
        self.assertIn("汇率", str(ctx.exception))

    def test_negative_scrap_rate_is_rejected(self) -> None:
        from cad_quote.costing import compute_material_cost

        with self.assertRaises(ValueError):
            compute_material_cost(self.features, self.materials["Q235B-3.0"], scrap_rate=-0.1)

    def test_result_is_json_serialisable(self) -> None:
        from cad_quote.costing import compute_material_cost

        line = compute_material_cost(self.features, self.materials["Q235B-3.0"], scrap_rate=0.15)
        json.dumps(line, ensure_ascii=False)
        for key in ("material_id", "material_name", "usage_quantity", "usage_unit",
                    "unit_price", "amount", "formula", "provenance", "scrap_rate"):
            self.assertIn(key, line)


if __name__ == "__main__":
    unittest.main()