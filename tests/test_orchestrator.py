"""S3-红：批量编排与阶段并行契约（cad_quote.orchestrator）。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MATERIALS = REPO_ROOT / "config" / "materials.json"
LABOR = REPO_ROOT / "config" / "labor_rates.json"
SAMPLES = [
    REPO_ROOT / "examples" / "sample_plate.dxf",
    REPO_ROOT / "examples" / "sample_bracket.dxf",
]
GENERATED_AT = "2026-01-01T00:00:00+00:00"


class RunBatchTest(unittest.TestCase):
    def test_processes_every_file(self) -> None:
        from cad_quote.orchestrator import run_batch

        result = run_batch(
            SAMPLES, material_id="Q235B-3.0", generated_at=GENERATED_AT,
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["quotes"]), 2)
        for quote in result["quotes"]:
            self.assertEqual(quote["schema"], "cad_quote/v1")
            self.assertGreater(quote["totals"]["total"], 0)

    def test_parallel_matches_sequential(self) -> None:
        from cad_quote.orchestrator import run_batch

        sequential = run_batch(SAMPLES, material_id="Q235B-3.0", max_workers=1,
                               generated_at=GENERATED_AT)
        parallel = run_batch(SAMPLES, material_id="Q235B-3.0", max_workers=4,
                             generated_at=GENERATED_AT)
        self.assertEqual(
            json.dumps(sequential["quotes"], sort_keys=True),
            json.dumps(parallel["quotes"], sort_keys=True),
        )

    def test_failure_is_isolated(self) -> None:
        from cad_quote.orchestrator import run_batch

        result = run_batch(
            [SAMPLES[0], REPO_ROOT / "examples" / "missing.dxf"],
            material_id="Q235B-3.0",
            generated_at=GENERATED_AT,
        )
        self.assertEqual(len(result["quotes"]), 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("missing.dxf", result["errors"][0]["path"])
        self.assertTrue(result["errors"][0]["error"])

    def test_unknown_material_fails_before_processing(self) -> None:
        from cad_quote.costing import ConfigError
        from cad_quote.orchestrator import run_batch

        with self.assertRaises(ConfigError) as ctx:
            run_batch(SAMPLES, material_id="NO-SUCH-MATERIAL")
        self.assertIn("NO-SUCH-MATERIAL", str(ctx.exception))

    def test_empty_input(self) -> None:
        from cad_quote.orchestrator import run_batch

        result = run_batch([], material_id="Q235B-3.0")
        self.assertEqual(result["quotes"], [])
        self.assertEqual(result["errors"], [])

    def test_default_config_paths_are_used(self) -> None:
        from cad_quote.orchestrator import default_config_paths, run_batch

        materials_path, labor_path = default_config_paths()
        self.assertTrue(materials_path.is_file())
        self.assertTrue(labor_path.is_file())
        result = run_batch(SAMPLES, material_id="Q235B-3.0", generated_at=GENERATED_AT)
        self.assertEqual(len(result["quotes"]), 2)


class StageExecutorSeamTest(unittest.TestCase):
    def test_marks_and_records_stage_calls(self) -> None:
        from cad_quote.orchestrator import InlineStageExecutor, run_batch

        inner = InlineStageExecutor(material_id="Q235B-3.0", scrap_rate=0.15)
        calls: list[tuple[str, str]] = []

        class Recording:
            def run_stage(self, stage: str, payload: dict) -> dict:
                calls.append((stage, Path(payload.get("path", "")).name))
                return inner.run_stage(stage, payload)

        result = run_batch(
            SAMPLES, material_id="Q235B-3.0", stage_executor=Recording(),
            max_workers=1, generated_at=GENERATED_AT,
        )
        self.assertEqual(len(result["quotes"]), 2)
        stages = [stage for stage, _ in calls]
        self.assertEqual(stages, ["features", "features", "material_cost", "labor",
                                  "material_cost", "labor"])
        self.assertTrue(all(payload_name for _, payload_name in calls))

    def test_payloads_are_json_serialisable(self) -> None:
        from cad_quote.orchestrator import InlineStageExecutor, run_batch

        inner = InlineStageExecutor(material_id="Q235B-3.0", scrap_rate=0.15)
        seen: list[dict] = []

        class Capture:
            def run_stage(self, stage: str, payload: dict) -> dict:
                json.dumps(payload, ensure_ascii=False)
                seen.append({"stage": stage, **payload})
                return inner.run_stage(stage, payload)

        run_batch([SAMPLES[0]], material_id="Q235B-3.0", stage_executor=Capture(),
                  generated_at=GENERATED_AT)
        self.assertTrue(seen)
        self.assertIn("path", seen[0])

    def test_malformed_stage_result_surfaces_as_file_error(self) -> None:
        from cad_quote.orchestrator import run_batch

        class Malformed:
            def run_stage(self, stage: str, payload: dict) -> dict:
                return {}

        result = run_batch([SAMPLES[0]], material_id="Q235B-3.0", stage_executor=Malformed(),
                           generated_at=GENERATED_AT)
        self.assertEqual(result["quotes"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("features", result["errors"][0]["error"])

    def test_stage_error_surfaces_as_file_error(self) -> None:
        from cad_quote.orchestrator import run_batch

        class Broken:
            def run_stage(self, stage: str, payload: dict) -> dict:
                raise RuntimeError("hermes 不可用")

        result = run_batch([SAMPLES[0]], material_id="Q235B-3.0", stage_executor=Broken(),
                           generated_at=GENERATED_AT)
        self.assertEqual(result["quotes"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("hermes", result["errors"][0]["error"])

    def test_shared_executor_is_concurrency_safe(self) -> None:
        from cad_quote.orchestrator import InlineStageExecutor, run_batch

        shared = InlineStageExecutor(material_id="Q235B-3.0")
        paths = SAMPLES * 4
        result = run_batch(
            paths, material_id="Q235B-3.0", stage_executor=shared,
            max_workers=8, generated_at=GENERATED_AT,
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["quotes"]), len(paths))
        first, second = result["quotes"][0], result["quotes"][1]
        self.assertNotEqual(first["source"]["file_name"], second["source"]["file_name"])
        # 同一 executor 复用两次结果必须一致（不得在实例上累积状态）
        again = run_batch(
            paths, material_id="Q235B-3.0", stage_executor=shared,
            max_workers=1, generated_at=GENERATED_AT,
        )
        self.assertEqual(
            json.dumps(result["quotes"], sort_keys=True),
            json.dumps(again["quotes"], sort_keys=True),
        )

    def test_inline_executor_loads_config_at_construction(self) -> None:
        from cad_quote.orchestrator import InlineStageExecutor

        executor = InlineStageExecutor(material_id="Q235B-3.0")
        # 构造期即读入只读配置：run_stage 期间不写实例状态（线程安全契约）
        self.assertTrue(executor._materials)
        self.assertTrue(executor._processes)


if __name__ == "__main__":
    unittest.main()