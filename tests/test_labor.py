"""S2-红：工时计算契约（cad_quote.labor）。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LABOR = REPO_ROOT / "config" / "labor_rates.json"
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"


def _features():
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features

    return extract_features(read_dxf(SAMPLE_PLATE))


class LoadProcessesTest(unittest.TestCase):
    def test_loads_processes_in_config_order(self) -> None:
        from cad_quote.labor import load_processes

        processes = load_processes(LABOR)
        self.assertEqual(
            [p.id for p in processes],
            ["laser_cut", "bend", "weld", "deburr", "assembly"],
        )
        laser = processes[0]
        self.assertEqual(laser.unit, "m")
        self.assertAlmostEqual(laser.norm_hours_per_unit, 0.02)
        self.assertAlmostEqual(laser.hourly_rate, 120.0)
        self.assertEqual(laser.currency, "CNY")

    def test_provenance_points_at_config_key(self) -> None:
        from cad_quote.labor import load_processes

        processes = load_processes(LABOR)
        self.assertIn("processes[laser_cut]", processes[0].provenance)
        self.assertIn("labor_rates.json", processes[0].provenance)

    def test_unsupported_unit_is_rejected(self) -> None:
        from cad_quote.labor import ConfigError, load_processes

        bad = Path(__import__("tempfile").NamedTemporaryFile("w", suffix=".json", delete=False,
                                                             encoding="utf-8").name)
        bad.write_text(
            json.dumps({"processes": [{"id": "x", "name": "x", "unit": "kg",
                                       "norm_hours_per_unit": 1.0, "hourly_rate": 1.0}]}),
            encoding="utf-8",
        )
        with self.assertRaises(ConfigError) as ctx:
            load_processes(bad)
        self.assertIn("unit", str(ctx.exception))

    def test_negative_norm_is_rejected(self) -> None:
        from cad_quote.labor import ConfigError, load_processes

        bad = Path(__import__("tempfile").NamedTemporaryFile("w", suffix=".json", delete=False,
                                                             encoding="utf-8").name)
        bad.write_text(
            json.dumps({"processes": [{"id": "x", "name": "x", "unit": "m",
                                       "norm_hours_per_unit": -1.0, "hourly_rate": 1.0}]}),
            encoding="utf-8",
        )
        with self.assertRaises(ConfigError):
            load_processes(bad)


class ComputeLaborCostTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.labor import load_processes

        self.features = _features()
        self.processes = load_processes(LABOR)

    def test_meter_unit_uses_cut_length(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        laser = next(line for line in lines if line["process_id"] == "laser_cut")
        expected_hours = (self.features.cut_length_mm / 1000.0) * 0.02
        self.assertAlmostEqual(laser["quantity"], self.features.cut_length_mm / 1000.0, places=9)
        self.assertAlmostEqual(laser["hours"], expected_hours, places=9)
        self.assertAlmostEqual(laser["amount"], expected_hours * 120.0, places=9)

    def test_piece_unit_uses_part_count(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        bend = next(line for line in lines if line["process_id"] == "bend")
        self.assertAlmostEqual(bend["quantity"], 1.0)
        self.assertAlmostEqual(bend["hours"], 0.15)
        self.assertAlmostEqual(bend["amount"], 0.15 * 110.0, places=9)

    def test_fixed_unit_uses_single_run(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        assembly = next(line for line in lines if line["process_id"] == "assembly")
        self.assertAlmostEqual(assembly["quantity"], 1.0)
        self.assertAlmostEqual(assembly["hours"], 0.3)

    def test_lines_keep_config_order_and_are_traceable(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        self.assertEqual([line["process_id"] for line in lines],
                         ["laser_cut", "bend", "weld", "deburr", "assembly"])
        for line in lines:
            self.assertIn("工程量", line["formula"])
            self.assertIn("定额", line["formula"])
            self.assertIn("processes[", line["provenance"])
            json.dumps(line, ensure_ascii=False)

    def test_explicit_currency_flows_into_rows_and_formula(self) -> None:
        from dataclasses import replace

        from cad_quote.labor import compute_labor_cost

        usd_processes = [replace(process, currency="USD") for process in self.processes]
        lines = compute_labor_cost(self.features, usd_processes, currency="USD")
        for line in lines:
            self.assertEqual(line["currency"], "USD")
            self.assertIn("USD", line["formula"])
            self.assertNotIn("CNY", line["formula"])

    def test_currency_defaults_to_labor_config_and_records_provenance(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        for line in lines:
            self.assertEqual(line["currency"], self.processes[0].currency)
            self.assertIn("labor_rates.json#currency", line["currency_provenance"])

    def test_explicit_currency_mismatch_raises(self) -> None:
        from cad_quote.labor import ConfigError, compute_labor_cost

        with self.assertRaises(ConfigError) as ctx:
            compute_labor_cost(self.features, self.processes, currency="USD")
        self.assertIn("USD", str(ctx.exception))
        self.assertIn("汇率", str(ctx.exception))

    def test_total_hours_and_amount_sum(self) -> None:
        from cad_quote.labor import compute_labor_cost

        lines = compute_labor_cost(self.features, self.processes)
        self.assertAlmostEqual(
            sum(line["hours"] for line in lines),
            sum(line["quantity"] * line["norm_hours_per_unit"] for line in lines),
            places=9,
        )
        self.assertAlmostEqual(
            sum(line["amount"] for line in lines),
            sum(line["hours"] * line["hourly_rate"] for line in lines),
            places=9,
        )

    def test_part_count_scales_per_piece_work(self) -> None:
        from cad_quote.labor import compute_labor_cost

        one = compute_labor_cost(self.features, self.processes, part_count=1)
        three = compute_labor_cost(self.features, self.processes, part_count=3)
        one_bend = next(line for line in one if line["process_id"] == "bend")
        three_bend = next(line for line in three if line["process_id"] == "bend")
        self.assertAlmostEqual(three_bend["hours"], one_bend["hours"] * 3, places=9)
        one_laser = next(line for line in one if line["process_id"] == "laser_cut")
        three_laser = next(line for line in three if line["process_id"] == "laser_cut")
        self.assertAlmostEqual(three_laser["hours"], one_laser["hours"], places=9)

    def test_zero_norm_yields_zero_cost(self) -> None:
        from cad_quote.labor import ProcessSpec, compute_labor_cost

        spec = ProcessSpec(
            id="idle", name="空闲", name_en="Idle", unit="m",
            norm_hours_per_unit=0.0, hourly_rate=100.0,
            provenance="test#processes[idle]",
        )
        lines = compute_labor_cost(self.features, [spec])
        self.assertEqual(lines[0]["hours"], 0.0)
        self.assertEqual(lines[0]["amount"], 0.0)


if __name__ == "__main__":
    unittest.main()