"""S3-红：报价单 PDF 导出契约（cad_quote.pdf）。"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MATERIALS = REPO_ROOT / "config" / "materials.json"
LABOR = REPO_ROOT / "config" / "labor_rates.json"
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"


def _quote(labor_extra: int = 0) -> dict:
    from cad_quote.costing import compute_material_cost, load_materials
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features
    from cad_quote.labor import ProcessSpec, compute_labor_cost, load_processes
    from cad_quote.quote import build_quote

    doc = read_dxf(SAMPLE_PLATE)
    features = extract_features(doc)
    materials = load_materials(MATERIALS)
    processes = load_processes(LABOR)
    extra = [
        ProcessSpec(
            id=f"extra_{index}", name=f"附加工序 {index}", name_en=f"Extra {index}",
            unit="m", norm_hours_per_unit=0.01 * (index + 1), hourly_rate=100.0,
            provenance=f"test#processes[extra_{index}]",
        )
        for index in range(labor_extra)
    ]
    return build_quote(
        source={"path": str(SAMPLE_PLATE), "file_name": SAMPLE_PLATE.name,
                "dxf_version": doc.version, "units": doc.units},
        features=features,
        material=compute_material_cost(features, materials["Q235B-3.0"], scrap_rate=0.15),
        labor=compute_labor_cost(features, processes + extra),
        tax_rate=0.13,
        generated_at="2026-01-01T00:00:00+00:00",
    )


class RenderPdfTest(unittest.TestCase):
    def setUp(self) -> None:
        from cad_quote.pdf import render_pdf

        self.quote = _quote()
        self.target = Path(tempfile.mkdtemp()) / "quote.pdf"
        self.path = render_pdf(self.quote, self.target)
        self.raw = Path(self.path).read_bytes()

    def test_writes_valid_pdf_envelope(self) -> None:
        self.assertTrue(self.path == self.target)
        self.assertTrue(self.raw.startswith(b"%PDF-1."), self.raw[:16])
        self.assertTrue(self.raw.rstrip().endswith(b"%%EOF"))

    def test_contains_quote_content(self) -> None:
        text = self.raw.decode("latin-1")
        for token in ("CAD QUOTE", "Material", "Labor", "Total", "Q235B-3.0"):
            self.assertIn(token, text)

    def test_has_exactly_one_page_for_short_quote(self) -> None:
        self.assertEqual(len(re.findall(rb"/Type\s*/Page[^s]", self.raw)), 1)

    def test_long_quote_paginates(self) -> None:
        from cad_quote.pdf import render_pdf

        target = Path(tempfile.mkdtemp()) / "long.pdf"
        render_pdf(_quote(labor_extra=60), target)
        raw = target.read_bytes()
        self.assertGreaterEqual(len(re.findall(rb"/Type\s*/Page[^s]", raw)), 2)

    def test_notes_use_english_translation_instead_of_question_marks(self) -> None:
        text = self.raw.decode("latin-1")
        self.assertNotIn("???", text)
        self.assertIn("Net material area", text)

    def test_non_ascii_text_does_not_break_pdf(self) -> None:
        self.assertNotIn(b"\x00", self.raw)
        text = self.raw.decode("latin-1")
        self.assertNotIn("«", text)

    def test_text_is_escaped(self) -> None:
        from cad_quote.pdf import render_pdf

        quote = _quote()
        quote["notes"].append("括号 (paren) 与反斜杠 \\ 需转义")
        target = Path(tempfile.mkdtemp()) / "escaped.pdf"
        render_pdf(quote, target)
        raw = target.read_bytes()
        self.assertTrue(raw.startswith(b"%PDF"))
        self.assertIn(b"paren", raw)


if __name__ == "__main__":
    unittest.main()