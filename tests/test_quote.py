"""S3-红：报价单汇总契约（cad_quote.quote）。"""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MATERIALS = REPO_ROOT / "config" / "materials.json"
LABOR = REPO_ROOT / "config" / "labor_rates.json"
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"


def _build(currency=None, row_currency=None, **overrides):
    """``row_currency`` 独立于报价币种，用于构造「行币种 ≠ 报价币种」的不一致场景。"""
    from dataclasses import replace

    from cad_quote.costing import compute_material_cost, load_materials
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features
    from cad_quote.labor import compute_labor_cost, load_processes
    from cad_quote.quote import build_quote

    doc = read_dxf(SAMPLE_PLATE)
    features = extract_features(doc)
    materials = load_materials(MATERIALS)
    processes = load_processes(LABOR)
    rows_currency = row_currency or currency or "CNY"
    spec = replace(materials["Q235B-3.0"], currency=rows_currency)
    material = compute_material_cost(
        features, spec, scrap_rate=0.15, currency=rows_currency
    )
    labor = compute_labor_cost(
        features, [replace(process, currency=rows_currency) for process in processes],
        currency=rows_currency,
    )
    kwargs = dict(
        source={
            "path": str(SAMPLE_PLATE),
            "file_name": SAMPLE_PLATE.name,
            "dxf_version": doc.version,
            "units": doc.units,
        },
        features=features,
        material=material,
        labor=labor,
        tax_rate=0.13,
        currency=currency,
        generated_at="2026-01-01T00:00:00+00:00",
    )
    kwargs.update(overrides)
    return build_quote(**kwargs)


class BuildQuoteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.quote = _build()

    def test_schema_and_sections(self) -> None:
        self.assertEqual(self.quote["schema"], "cad_quote/v1")
        for key in ("source", "features", "material", "labor", "totals", "notes", "generated_at"):
            self.assertIn(key, self.quote)

    def test_totals_are_consistent(self) -> None:
        totals = self.quote["totals"]
        material_cost = self.quote["material"]["amount"]
        labor_cost = sum(line["amount"] for line in self.quote["labor"])
        self.assertAlmostEqual(totals["material_cost"], material_cost, places=9)
        self.assertAlmostEqual(totals["labor_cost"], labor_cost, places=9)
        self.assertAlmostEqual(totals["subtotal"], material_cost + labor_cost, places=9)
        self.assertAlmostEqual(totals["tax"], totals["subtotal"] * 0.13, places=9)
        self.assertAlmostEqual(totals["total"], totals["subtotal"] + totals["tax"], places=9)
        self.assertEqual(totals["currency"], "CNY")

    def test_non_cny_currency_is_consistent_across_all_rows(self) -> None:
        quote = _build(currency="USD")
        self.assertEqual(quote["totals"]["currency"], "USD")
        material = quote["material"]
        self.assertEqual(material["currency"], "USD")
        self.assertIn("USD", material["formula"])
        self.assertNotIn("CNY", material["formula"])
        for line in quote["labor"]:
            self.assertEqual(line["currency"], "USD")
            self.assertIn("USD", line["formula"])
            self.assertNotIn("CNY", line["formula"])

    def test_row_currency_mismatch_raises_instead_of_relabelling(self) -> None:
        """Optional-2：行币种与报价币种不一致必须失败，不得静默改写行币种与公式文案。"""
        from cad_quote.costing import ConfigError

        with self.assertRaises(ConfigError) as ctx:
            _build(currency="USDT", row_currency="USD")
        message = str(ctx.exception)
        self.assertIn("USD", message)
        self.assertIn("USDT", message)
        # 不得出现「已按报价币种改写」式的静默行为
        self.assertIn("汇率", message)

    def test_currency_provenance_is_recorded(self) -> None:
        from cad_quote.policy import load_policy

        self.assertIn("quote_policy.json#currency", _build()["totals"]["currency_provenance"])
        explicit = _build(currency="USD")
        self.assertEqual(explicit["totals"]["currency_provenance"], "调用方入参 currency")

    def test_reproducible_for_fixed_generated_at(self) -> None:
        again = _build()
        self.assertEqual(json.dumps(self.quote, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_default_notes_explain_assumptions(self) -> None:
        joined = " ".join(self.quote["notes"])
        self.assertIn("净面积", joined)
        self.assertIn("占位", joined)
        self.assertIn("PDF", joined)

    def test_feature_warnings_become_notes(self) -> None:
        quote = _build(extra_notes=["自定义备注"])
        self.assertIn("自定义备注", quote["notes"])
        self.assertTrue(any("INSERT" in note or "未展开" in note for note in _bracket_quote()["notes"]))

    def test_features_dict_is_embedded(self) -> None:
        payload = self.quote["features"]
        self.assertEqual(payload["counts"], {"CIRCLE": 4, "LWPOLYLINE": 1})
        self.assertAlmostEqual(payload["cut_length_mm"], 1000.0 + 8 * math.pi * 6.0)

    def test_negative_tax_rate_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _build(tax_rate=-0.01)


def _bracket_quote() -> dict:
    from cad_quote.costing import compute_material_cost, load_materials
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features
    from cad_quote.labor import compute_labor_cost, load_processes
    from cad_quote.quote import build_quote

    path = REPO_ROOT / "examples" / "sample_bracket.dxf"
    doc = read_dxf(path)
    features = extract_features(doc)
    materials = load_materials(MATERIALS)
    processes = load_processes(LABOR)
    return build_quote(
        source={"path": str(path), "file_name": path.name,
                "dxf_version": doc.version, "units": doc.units},
        features=features,
        material=compute_material_cost(features, materials["Q235B-3.0"], scrap_rate=0.15),
        labor=compute_labor_cost(features, processes),
        tax_rate=0.13,
        generated_at="2026-01-01T00:00:00+00:00",
    )


class ZeroMaterialAreaNotesTest(unittest.TestCase):
    """R1：只有 LINE 轮廓 + 圆孔时净面积为 0，材料成本 0 必须在 notes 里告警。"""

    def test_zero_net_area_warning_reaches_notes(self) -> None:
        import tempfile

        try:
            from dxf_builder import build_dxf, circle, line
        except ImportError:
            from tests.dxf_builder import build_dxf, circle, line

        from cad_quote.costing import compute_material_cost, load_materials
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features
        from cad_quote.labor import compute_labor_cost, load_processes
        from cad_quote.quote import build_quote

        target = Path(
            tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False, encoding="utf-8").name
        )
        target.write_text(
            build_dxf(
                [
                    line(0, 0, 100, 0),
                    line(100, 0, 100, 100),
                    line(100, 100, 0, 100),
                    line(0, 100, 0, 0),
                    circle(30, 30, 5),
                    circle(70, 70, 5),
                ]
            ),
            encoding="utf-8",
        )
        doc = read_dxf(target)
        features = extract_features(doc)
        quote = build_quote(
            source={"path": str(target), "file_name": target.name,
                    "dxf_version": doc.version, "units": doc.units},
            features=features,
            material=compute_material_cost(features, load_materials(MATERIALS)["Q235B-3.0"]),
            labor=compute_labor_cost(features, load_processes(LABOR)),
            generated_at="2026-01-01T00:00:00+00:00",
        )
        self.assertAlmostEqual(quote["material"]["amount"], 0.0)
        self.assertTrue(
            any("净材料面积" in note for note in quote["notes"]),
            quote["notes"],
        )


class RenderMarkdownTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.quote import render_markdown

        self.text = render_markdown(_build())

    def test_sections_present(self) -> None:
        for heading in ("## 特征摘要", "## 材料成本", "## 工时", "## 汇总"):
            self.assertIn(heading, self.text)

    def test_content_is_traceable(self) -> None:
        self.assertIn("Q235B-3.0", self.text)
        self.assertIn("净面积", self.text)
        self.assertIn("激光切割", self.text)
        self.assertIn("总价", self.text)
        self.assertIn("config/materials.json", self.text)

    def test_totals_appear_with_currency(self) -> None:
        totals = _build()["totals"]
        self.assertIn(f"{totals['total']:.2f}", self.text)
        self.assertIn("CNY", self.text)


if __name__ == "__main__":
    unittest.main()