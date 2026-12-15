"""R2-红：报价级配置（损耗率 / 税率）外置契约（cad_quote.policy）。"""

from __future__ import annotations

import inspect
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
POLICY = REPO_ROOT / "config" / "quote_policy.json"
MATERIALS = REPO_ROOT / "config" / "materials.json"
LABOR = REPO_ROOT / "config" / "labor_rates.json"
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"
GENERATED_AT = "2026-01-01T00:00:00+00:00"


def _write_json(payload: dict) -> Path:
    path = Path(tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8").name)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class LoadPolicyTest(unittest.TestCase):
    def test_default_config_is_shipped_and_loadable(self) -> None:
        from cad_quote.policy import default_policy_path, load_policy

        self.assertEqual(default_policy_path(), POLICY)
        self.assertTrue(POLICY.is_file())
        policy = load_policy(POLICY)
        self.assertAlmostEqual(policy.scrap_rate, 0.15)
        self.assertAlmostEqual(policy.tax_rate, 0.13)
        self.assertEqual(policy.currency, "CNY")
        self.assertAlmostEqual(policy.part_count, 1.0)

    def test_provenance_points_at_config_key(self) -> None:
        from cad_quote.policy import load_policy

        policy = load_policy(POLICY)
        self.assertIn("quote_policy.json", policy.provenance)

    def test_negative_values_are_rejected(self) -> None:
        from cad_quote.config import ConfigError
        from cad_quote.policy import load_policy

        for key in ("scrap_rate", "tax_rate", "part_count"):
            payload = json.loads(POLICY.read_text(encoding="utf-8"))
            payload[key] = -0.01
            with self.assertRaises(ConfigError) as ctx:
                load_policy(_write_json(payload))
            self.assertIn(key, str(ctx.exception))

    def test_missing_or_bad_fields_are_rejected(self) -> None:
        from cad_quote.config import ConfigError
        from cad_quote.policy import load_policy

        payload = json.loads(POLICY.read_text(encoding="utf-8"))
        payload.pop("tax_rate")
        with self.assertRaises(ConfigError) as ctx:
            load_policy(_write_json(payload))
        self.assertIn("tax_rate", str(ctx.exception))

        payload = json.loads(POLICY.read_text(encoding="utf-8"))
        payload["currency"] = ""
        with self.assertRaises(ConfigError):
            load_policy(_write_json(payload))

    def test_custom_config_changes_the_caliber(self) -> None:
        from cad_quote.policy import load_policy

        policy = load_policy(
            _write_json({"scrap_rate": 0.3, "tax_rate": 0.06, "currency": "USD", "part_count": 2.0})
        )
        self.assertAlmostEqual(policy.scrap_rate, 0.3)
        self.assertAlmostEqual(policy.tax_rate, 0.06)
        self.assertEqual(policy.currency, "USD")
        self.assertAlmostEqual(policy.part_count, 2.0)


class NoHardcodedRateTest(unittest.TestCase):
    """代码默认值必须是「取配置」，不得把 0.15 / 0.13 写进签名。"""

    def test_signatures_default_to_none(self) -> None:
        from cad_quote.costing import compute_material_cost
        from cad_quote.orchestrator import InlineStageExecutor, process_file, run_batch
        from cad_quote.quote import build_quote

        for function, parameter in (
            (compute_material_cost, "scrap_rate"),
            (build_quote, "tax_rate"),
            (build_quote, "currency"),
            (process_file, "scrap_rate"),
            (process_file, "tax_rate"),
            (process_file, "currency"),
            (run_batch, "scrap_rate"),
            (run_batch, "tax_rate"),
            (run_batch, "currency"),
            (InlineStageExecutor.__init__, "scrap_rate"),
        ):
            with self.subTest(function=getattr(function, "__qualname__", function), parameter=parameter):
                default = inspect.signature(function).parameters[parameter].default
                self.assertIsNone(default)


class PolicyDrivenCostTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.costing import load_materials
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features

        self.features = extract_features(read_dxf(SAMPLE_PLATE))
        self.spec = load_materials(MATERIALS)["Q235B-3.0"]

    def test_material_cost_defaults_to_policy_scrap_rate(self) -> None:
        from cad_quote.costing import compute_material_cost
        from cad_quote.policy import load_policy

        policy = load_policy(POLICY)
        line = compute_material_cost(self.features, self.spec)
        self.assertAlmostEqual(line["scrap_rate"], policy.scrap_rate)
        self.assertIn("quote_policy.json#scrap_rate", line["scrap_rate_provenance"])
        # 净值 × 板厚 × 密度 × (1 + 配置损耗率)
        expected = (
            self.features.net_material_area_mm2
            / 1_000_000.0
            * (self.spec.thickness_mm / 1000.0)
            * self.spec.density_kg_per_m3
            * (1.0 + policy.scrap_rate)
        )
        self.assertAlmostEqual(line["usage_quantity"], expected, places=9)

    def test_explicit_scrap_rate_overrides_policy(self) -> None:
        from cad_quote.costing import compute_material_cost

        line = compute_material_cost(self.features, self.spec, scrap_rate=0.25)
        self.assertAlmostEqual(line["scrap_rate"], 0.25)
        self.assertNotIn("quote_policy.json", line["scrap_rate_provenance"])

    def test_custom_policy_changes_usage(self) -> None:
        from cad_quote.costing import compute_material_cost
        from cad_quote.policy import load_policy

        custom = load_policy(
            _write_json({"scrap_rate": 0.5, "tax_rate": 0.06, "currency": "CNY", "part_count": 1.0})
        )
        base = compute_material_cost(self.features, self.spec, scrap_rate=0.0)
        with_policy = compute_material_cost(self.features, self.spec, policy=custom)
        self.assertAlmostEqual(with_policy["usage_quantity"], base["usage_quantity"] * 1.5, places=9)


class PolicyDrivenQuoteTest(unittest.TestCase):
    def _quote(self, row_currency: str | None = None, **kwargs):
        """``row_currency`` 显式指定时，成本行按该币种计价（用于币种一致性用例）。"""
        from dataclasses import replace

        from cad_quote.costing import compute_material_cost, load_materials
        from cad_quote.dxf import read_dxf
        from cad_quote.features import extract_features
        from cad_quote.labor import compute_labor_cost, load_processes
        from cad_quote.quote import build_quote

        doc = read_dxf(SAMPLE_PLATE)
        features = extract_features(doc)
        processes = load_processes(LABOR)
        rows_currency = row_currency or "CNY"
        spec = replace(load_materials(MATERIALS)["Q235B-3.0"], currency=rows_currency)
        return build_quote(
            source={"path": str(SAMPLE_PLATE), "file_name": SAMPLE_PLATE.name,
                    "dxf_version": doc.version, "units": doc.units},
            features=features,
            material=compute_material_cost(features, spec, currency=rows_currency),
            labor=compute_labor_cost(
                features,
                [replace(process, currency=rows_currency) for process in processes],
                currency=rows_currency,
            ),
            generated_at=GENERATED_AT,
            **kwargs,
        )

    def test_tax_rate_defaults_to_policy(self) -> None:
        from cad_quote.policy import load_policy

        policy = load_policy(POLICY)
        quote = self._quote()
        totals = quote["totals"]
        self.assertAlmostEqual(totals["tax_rate"], policy.tax_rate)
        self.assertAlmostEqual(totals["tax"], totals["subtotal"] * policy.tax_rate, places=9)
        self.assertEqual(totals["currency"], policy.currency)
        self.assertIn("quote_policy.json#tax_rate", totals["tax_rate_provenance"])

    def test_policy_currency_flows_into_rows_and_formula(self) -> None:
        from cad_quote.policy import load_policy

        policy_path = _write_json(
            {"scrap_rate": 0.15, "tax_rate": 0.13, "currency": "USD", "part_count": 1.0}
        )
        quote = self._quote(row_currency="USD", policy=load_policy(policy_path))
        self.assertEqual(quote["totals"]["currency"], "USD")
        self.assertEqual(quote["material"]["currency"], "USD")
        self.assertIn("USD", quote["material"]["formula"])
        self.assertNotIn("CNY", quote["material"]["formula"])
        for line in quote["labor"]:
            self.assertEqual(line["currency"], "USD")
            self.assertIn("USD", line["formula"])
            self.assertNotIn("CNY", line["formula"])

    def test_policy_currency_mismatch_raises(self) -> None:
        """Optional-2：报价币种（USD）与成本行币种（CNY）不一致 → fail-closed，不静默改写。"""
        from cad_quote.costing import ConfigError
        from cad_quote.policy import load_policy

        policy_path = _write_json(
            {"scrap_rate": 0.15, "tax_rate": 0.13, "currency": "USD", "part_count": 1.0}
        )
        with self.assertRaises(ConfigError) as ctx:
            self._quote(policy=load_policy(policy_path))
        self.assertIn("汇率", str(ctx.exception))

    def test_explicit_tax_rate_overrides_policy(self) -> None:
        quote = self._quote(tax_rate=0.06)
        self.assertAlmostEqual(quote["totals"]["tax_rate"], 0.06)
        self.assertNotIn("quote_policy.json", quote["totals"]["tax_rate_provenance"])


class PolicyDrivenOrchestratorTest(unittest.TestCase):
    def test_run_batch_uses_policy_defaults(self) -> None:
        from cad_quote.orchestrator import run_batch
        from cad_quote.policy import load_policy

        policy = load_policy(POLICY)
        result = run_batch([SAMPLE_PLATE], material_id="Q235B-3.0", generated_at=GENERATED_AT)
        quote = result["quotes"][0]
        self.assertAlmostEqual(quote["material"]["scrap_rate"], policy.scrap_rate)
        self.assertAlmostEqual(quote["totals"]["tax_rate"], policy.tax_rate)
        # 走阶段编排时也要保留「口径来自配置」的出处，不能退化成「调用方入参」
        self.assertIn("quote_policy.json#scrap_rate", quote["material"]["scrap_rate_provenance"])
        self.assertIn("quote_policy.json#tax_rate", quote["totals"]["tax_rate_provenance"])

    def test_run_batch_non_cny_currency_is_consistent(self) -> None:
        from dataclasses import replace

        from cad_quote.costing import load_materials
        from cad_quote.labor import load_processes
        from cad_quote.orchestrator import run_batch

        result = run_batch(
            [SAMPLE_PLATE],
            material_id="Q235B-3.0",
            materials={key: replace(spec, currency="USD")
                       for key, spec in load_materials(MATERIALS).items()},
            processes=[replace(process, currency="USD") for process in load_processes(LABOR)],
            currency="USD",
            generated_at=GENERATED_AT,
        )
        quote = result["quotes"][0]
        self.assertEqual(quote["totals"]["currency"], "USD")
        self.assertEqual(quote["material"]["currency"], "USD")
        self.assertIn("USD", quote["material"]["formula"])
        self.assertNotIn("CNY", quote["material"]["formula"])
        for line in quote["labor"]:
            self.assertEqual(line["currency"], "USD")
            self.assertIn("USD", line["formula"])
            self.assertNotIn("CNY", line["formula"])

    def test_run_batch_currency_mismatch_is_isolated_not_relabelled(self) -> None:
        """Optional-2：批量下币种不一致按单文件失败隔离上报，不得静默改标币种。"""
        from cad_quote.orchestrator import run_batch

        result = run_batch(
            [SAMPLE_PLATE], material_id="Q235B-3.0", currency="USD", generated_at=GENERATED_AT
        )
        self.assertEqual(result["quotes"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("币种", result["errors"][0]["error"])

    def test_run_batch_explicit_overrides_win(self) -> None:
        from cad_quote.orchestrator import run_batch

        result = run_batch(
            [SAMPLE_PLATE], material_id="Q235B-3.0",
            scrap_rate=0.3, tax_rate=0.06, generated_at=GENERATED_AT,
        )
        quote = result["quotes"][0]
        self.assertAlmostEqual(quote["material"]["scrap_rate"], 0.3)
        self.assertAlmostEqual(quote["totals"]["tax_rate"], 0.06)


class PolicyDrivenCliTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.cli import main

        self.main = main
        self.out = Path(tempfile.mkdtemp())

    def _quote_json(self, stem: str = "sample_plate") -> dict:
        return json.loads((self.out / f"{stem}.quote.json").read_text(encoding="utf-8"))

    def test_default_run_uses_config_rates(self) -> None:
        from cad_quote.policy import load_policy

        policy = load_policy(POLICY)
        code = self.main(["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out), "--no-pdf"])
        self.assertEqual(code, 0)
        payload = self._quote_json()
        self.assertAlmostEqual(payload["material"]["scrap_rate"], policy.scrap_rate)
        self.assertAlmostEqual(payload["totals"]["tax_rate"], policy.tax_rate)

    def test_policy_config_flag_changes_caliber_without_code_change(self) -> None:
        custom = _write_json({"scrap_rate": 0.4, "tax_rate": 0.06, "currency": "CNY", "part_count": 1.0})
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out),
             "--policy-config", str(custom), "--no-pdf"]
        )
        self.assertEqual(code, 0)
        payload = self._quote_json()
        self.assertAlmostEqual(payload["material"]["scrap_rate"], 0.4)
        self.assertAlmostEqual(payload["totals"]["tax_rate"], 0.06)

    def test_cli_flags_still_override_policy(self) -> None:
        custom = _write_json({"scrap_rate": 0.4, "tax_rate": 0.06, "currency": "CNY", "part_count": 1.0})
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out),
             "--policy-config", str(custom), "--scrap-rate", "0.25", "--tax-rate", "0.02", "--no-pdf"]
        )
        self.assertEqual(code, 0)
        payload = self._quote_json()
        self.assertAlmostEqual(payload["material"]["scrap_rate"], 0.25)
        self.assertAlmostEqual(payload["totals"]["tax_rate"], 0.02)


if __name__ == "__main__":
    unittest.main()