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


def _quote(labor_extra: int = 0, extra_notes: list[str] | None = None) -> dict:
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
        extra_notes=extra_notes,
    )


def _zero_net_area_quote() -> dict:
    """只有 LINE 外框 + 圆孔的图纸：净面积为 0，报价单必须带告警。"""
    try:  # discover -s tests 时 tests/ 在 sys.path 上
        from dxf_builder import build_dxf, circle, line
    except ImportError:
        from tests.dxf_builder import build_dxf, circle, line

    from cad_quote.costing import compute_material_cost, load_materials
    from cad_quote.dxf import read_dxf
    from cad_quote.features import extract_features
    from cad_quote.labor import compute_labor_cost, load_processes
    from cad_quote.quote import build_quote

    target = Path(tempfile.mkdtemp()) / "only_circle.dxf"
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
    return build_quote(
        source={"path": str(target), "file_name": target.name,
                "dxf_version": doc.version, "units": doc.units},
        features=features,
        material=compute_material_cost(features, load_materials(MATERIALS)["Q235B-3.0"]),
        labor=compute_labor_cost(features, load_processes(LABOR)),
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

    def test_material_english_name_is_rendered(self) -> None:
        """Nit-5：成本行键为 material_name_en，PDF 材料英文名不得恒为 '-'。"""
        text = self.raw.decode("latin-1")
        self.assertIn("Q235B steel plate 3mm", text)
        self.assertNotIn("Q235B-3.0 (-)", text)

    def test_notes_render_english_sections_only(self) -> None:
        """Optional-1：PDF NOTES 按语义分区渲染英文备注，不再压榨中文残片。"""
        text = self.raw.decode("latin-1")
        self.assertIn("Net material area = outer profile area", text)
        # 无中文附加备注时不出现「省略」行，也不再出现被丢弃后的数字/实体名碎片
        self.assertNotIn("localized note(s) omitted", text)
        self.assertNotRegex(text, r"- \d+ LWPOLYLINE/POLYLINE")

    def test_localized_extra_note_is_summarised_once(self) -> None:
        from cad_quote.pdf import render_pdf

        quote = _quote(extra_notes=["补充口径：本报价仅供内部核对"])
        target = Path(tempfile.mkdtemp()) / "localized.pdf"
        render_pdf(quote, target)
        text = target.read_bytes().decode("latin-1")
        # 括号在 PDF 字面量里会被转义成 \( \)，断言避开括号本身
        self.assertIn("1 localized note", text)
        self.assertIn("omitted from the PDF", text)
        self.assertIn("see the Markdown quote for the full text", text)

    def test_zero_net_area_warning_is_readable_in_pdf(self) -> None:
        """Optional-1：零净面积告警在 PDF 中必须是完整英文句，而不是 ASCII 残片。"""
        from cad_quote.pdf import render_pdf

        quote = _zero_net_area_quote()
        target = Path(tempfile.mkdtemp()) / "only_circle.pdf"
        render_pdf(quote, target)
        text = target.read_bytes().decode("latin-1")
        self.assertIn("Net material area is 0", text)
        self.assertIn("closed outline", text)
        # 中文被丢弃后残留的数字/实体名碎片（如 "- 0 LWPOLYLINE/POLYLINE 0.000 mm"）不得出现
        self.assertNotRegex(text, r"- \d+ LWPOLYLINE/POLYLINE")
        self.assertNotIn("???", text)

    def test_text_is_escaped(self) -> None:
        from cad_quote.pdf import render_pdf

        quote = _quote()
        # 走 notes_en（PDF 实际渲染的语义分区）验证括号 / 反斜杠转义
        quote["notes_en"].append("brackets (paren) and backslash \\ need escaping")
        target = Path(tempfile.mkdtemp()) / "escaped.pdf"
        render_pdf(quote, target)
        raw = target.read_bytes()
        self.assertTrue(raw.startswith(b"%PDF"))
        self.assertIn(b"brackets \\(paren\\)", raw)
        self.assertIn(b"backslash \\\\ need escaping", raw)


if __name__ == "__main__":
    unittest.main()