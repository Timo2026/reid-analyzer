"""S3-红：命令行入口契约（cad_quote.cli）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"
SAMPLE_BRACKET = REPO_ROOT / "examples" / "sample_bracket.dxf"


class QuoteCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.cli import main

        self.main = main
        self.out = Path(tempfile.mkdtemp())

    def test_single_file_produces_three_artifacts(self) -> None:
        code = self.main(["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out)])
        self.assertEqual(code, 0)
        stem = SAMPLE_PLATE.stem
        for suffix in (".quote.json", ".quote.md", ".pdf"):
            self.assertTrue((self.out / f"{stem}{suffix}").is_file(), suffix)
        payload = json.loads((self.out / f"{stem}.quote.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], "cad_quote/v1")
        self.assertGreater(payload["totals"]["total"], 0)

    def test_batch_produces_artifacts_per_file(self) -> None:
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), str(SAMPLE_BRACKET), "--out", str(self.out)]
        )
        self.assertEqual(code, 0)
        for sample in (SAMPLE_PLATE, SAMPLE_BRACKET):
            self.assertTrue((self.out / f"{sample.stem}.quote.json").is_file())

    def test_no_pdf_flag_skips_pdf(self) -> None:
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out), "--no-pdf"]
        )
        self.assertEqual(code, 0)
        self.assertFalse((self.out / f"{SAMPLE_PLATE.stem}.pdf").exists())
        self.assertTrue((self.out / f"{SAMPLE_PLATE.stem}.quote.md").is_file())

    def test_material_and_rate_flags_are_applied(self) -> None:
        code = self.main(
            [
                "quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out),
                "--material", "SUS304-2.0", "--scrap-rate", "0.25", "--tax-rate", "0.06",
            ]
        )
        self.assertEqual(code, 0)
        payload = json.loads((self.out / f"{SAMPLE_PLATE.stem}.quote.json").read_text("utf-8"))
        self.assertEqual(payload["material"]["material_id"], "SUS304-2.0")
        self.assertAlmostEqual(payload["material"]["scrap_rate"], 0.25)
        self.assertAlmostEqual(payload["totals"]["tax_rate"], 0.06)

    def test_duplicate_file_stems_do_not_overwrite(self) -> None:
        import shutil

        twin_dir = Path(tempfile.mkdtemp())
        twin = twin_dir / "sample_plate.dxf"
        shutil.copyfile(SAMPLE_PLATE, twin)
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), str(twin), "--out", str(self.out), "--no-pdf"]
        )
        self.assertEqual(code, 0)
        produced = sorted(path.name for path in self.out.glob("*.quote.json"))
        self.assertEqual(produced, ["sample_plate-2.quote.json", "sample_plate.quote.json"])

    def test_unknown_material_exits_non_zero_with_message(self) -> None:
        code = self.main(
            ["quote", "--input", str(SAMPLE_PLATE), "--out", str(self.out),
             "--material", "NOT-A-MATERIAL"]
        )
        self.assertNotEqual(code, 0)

    def test_missing_input_file_exits_non_zero(self) -> None:
        code = self.main(
            ["quote", "--input", str(self.out / "nope.dxf"), "--out", str(self.out)]
        )
        self.assertNotEqual(code, 0)
        self.assertFalse((self.out / "nope.quote.json").exists())


class AnalyzeCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.cli import main

        self.main = main
        self.out = Path(tempfile.mkdtemp())

    def test_analyze_writes_features_json(self) -> None:
        target = self.out / "features.json"
        code = self.main(["analyze", "--input", str(SAMPLE_PLATE), "--out", str(target)])
        self.assertEqual(code, 0)
        payload = json.loads(target.read_text(encoding="utf-8"))
        # Nit（carry-over）：分析结果始终是同一个信封结构，调用方无需按成功/失败分支
        self.assertEqual(payload["errors"], [])
        self.assertEqual(len(payload["files"]), 1)
        self.assertEqual(payload["files"][0]["counts"], {"CIRCLE": 4, "LWPOLYLINE": 1})
        self.assertIn("net_material_area_mm2", payload["files"][0])

    def test_analyze_isolates_per_file_failure(self) -> None:
        target = self.out / "features.json"
        missing = self.out / "missing.dxf"
        code = self.main(
            ["analyze", "--input", str(SAMPLE_PLATE), str(missing), "--out", str(target)]
        )
        self.assertNotEqual(code, 0)  # 与 quote 同口径：有失败即非 0
        payload = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["files"]), 1)
        self.assertEqual(payload["files"][0]["counts"], {"CIRCLE": 4, "LWPOLYLINE": 1})
        self.assertEqual(len(payload["errors"]), 1)
        self.assertIn("missing.dxf", payload["errors"][0]["path"])

    def test_analyze_envelope_is_stable_for_one_and_many_inputs(self) -> None:
        single = self.out / "single.json"
        many = self.out / "many.json"
        self.assertEqual(
            self.main(["analyze", "--input", str(SAMPLE_PLATE), "--out", str(single)]), 0
        )
        self.assertEqual(
            self.main(
                ["analyze", "--input", str(SAMPLE_PLATE), str(SAMPLE_BRACKET),
                 "--out", str(many)]
            ),
            0,
        )
        single_payload = json.loads(single.read_text(encoding="utf-8"))
        many_payload = json.loads(many.read_text(encoding="utf-8"))
        # 两态合一：两种输入规模都返回 {files: [...], errors: []}，且 files 元素结构一致
        for payload in (single_payload, many_payload):
            self.assertEqual(set(payload), {"files", "errors"})
            self.assertEqual(payload["errors"], [])
        self.assertEqual(len(single_payload["files"]), 1)
        self.assertEqual(len(many_payload["files"]), 2)
        self.assertEqual(
            set(single_payload["files"][0]), set(many_payload["files"][0])
        )


if __name__ == "__main__":
    unittest.main()