"""S1-红：DXF 解析契约（cad_quote.dxf）。"""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

try:  # discover -s tests 时 tests/ 在 sys.path 上
    from dxf_builder import build_dxf, circle, insert, line
except ImportError:  # python3 -m unittest tests.test_xxx 时
    from tests.dxf_builder import build_dxf, circle, insert, line

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PLATE = REPO_ROOT / "examples" / "sample_plate.dxf"
SAMPLE_BRACKET = REPO_ROOT / "examples" / "sample_bracket.dxf"


def _write(text: str) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return Path(handle.name)


def _write_bytes(raw: bytes) -> Path:
    handle = tempfile.NamedTemporaryFile("wb", suffix=".dxf", delete=False)
    handle.write(raw)
    handle.close()
    return Path(handle.name)


class EncodingDetectionTest(unittest.TestCase):
    """Optional（carry-over）：编码探测顺序与不可达分支——不得静默按 GBK 吃掉 cp1252 字节。"""

    def test_dwgcodepage_selects_codepage_instead_of_gbk(self) -> None:
        from cad_quote.dxf import read_dxf

        layer = "OUTL\u2019INE"  # cp1252 单字节 0x92（’）
        text = build_dxf([line(0, 0, 5, 0, layer=layer)], layers=("0", layer),
                         dwgcodepage="ANSI_1252")
        doc = read_dxf(_write_bytes(text.encode("cp1252")))
        self.assertIn(layer, doc.layers, doc.layers)
        self.assertNotIn("OUTL\u6250INE", " ".join(doc.layers))
        self.assertTrue(
            any(warning.code == "encoding_non_utf8" for warning in doc.warnings), doc.warnings
        )

    def test_gbk_fallback_without_codepage_warns(self) -> None:
        from cad_quote.dxf import read_dxf

        layer = "外轮廓"
        text = build_dxf([line(0, 0, 5, 0, layer=layer)], layers=("0", layer))
        doc = read_dxf(_write_bytes(text.encode("gbk")))
        self.assertIn(layer, doc.layers, doc.layers)
        warning = next(w for w in doc.warnings if w.code == "encoding_non_utf8")
        self.assertIn("gbk", warning.message)
        self.assertTrue(warning.message_en.isascii(), warning.message_en)

    def test_utf8_drawings_do_not_warn_about_encoding(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(_write(build_dxf([line(0, 0, 5, 0)])))
        self.assertFalse(any(w.code == "encoding_non_utf8" for w in doc.warnings), doc.warnings)

    def test_undecodable_bytes_raise_instead_of_silent_mojibake(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        # 0x81：UTF-8 非法、GBK 引导字节缺少合法后继、cp1252 未定义 → 三种都失败
        with self.assertRaises(DxfError) as ctx:
            read_dxf(_write_bytes(b"\x81\n\x81\n"))
        self.assertIn("编码", str(ctx.exception))


class ReadDxfTest(unittest.TestCase):
    def test_parses_plate_entity_counts(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(SAMPLE_PLATE)
        counts: dict[str, int] = {}
        for entity in doc.entities:
            counts[entity.type] = counts.get(entity.type, 0) + 1
        self.assertEqual(counts, {"LWPOLYLINE": 1, "CIRCLE": 4})

    def test_reads_header_version_and_units(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(SAMPLE_PLATE)
        self.assertEqual(doc.version, "R2000")
        self.assertEqual(doc.units, "mm")
        self.assertAlmostEqual(doc.unit_scale, 1.0)

    def test_reads_layers(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(SAMPLE_BRACKET)
        self.assertIn("OUTLINE", doc.layers)
        self.assertIn("HOLES", doc.layers)

    def test_lwpolyline_vertices_and_closed_flag(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(SAMPLE_PLATE)
        poly = next(e for e in doc.entities if e.type == "LWPOLYLINE")
        self.assertTrue(poly.attrs["closed"])
        self.assertEqual(poly.attrs["points"][0], (0.0, 0.0))
        self.assertEqual(poly.attrs["points"][2], (300.0, 200.0))

    def test_polyline_vertex_children_are_folded_into_parent(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(
            build_dxf(
                [
                    [
                        "0", "POLYLINE", "8", "OUTLINE", "70", "1",
                        "0", "VERTEX", "8", "OUTLINE", "10", "0.0", "20", "0.0",
                        "0", "VERTEX", "8", "OUTLINE", "10", "10.0", "20", "0.0",
                        "0", "VERTEX", "8", "OUTLINE", "10", "10.0", "20", "10.0",
                        "0", "SEQEND", "8", "OUTLINE",
                    ]
                ]
            )
        )
        doc = read_dxf(path)
        self.assertEqual(len(doc.entities), 1)
        poly = doc.entities[0]
        self.assertEqual(poly.type, "POLYLINE")
        self.assertTrue(poly.attrs["closed"])
        self.assertEqual(len(poly.attrs["points"]), 3)
        self.assertFalse([e for e in doc.entities if e.type in {"VERTEX", "SEQEND"}])

    def test_unsupported_version_raises_with_supported_list(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        path = _write(build_dxf([line(0, 0, 10, 0)], version="AC1006"))
        with self.assertRaises(DxfError) as ctx:
            read_dxf(path)
        self.assertIn("AC1006", str(ctx.exception))
        self.assertIn("R2000", str(ctx.exception))

    def test_binary_dxf_is_rejected(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        handle = tempfile.NamedTemporaryFile("wb", suffix=".dxf", delete=False)
        handle.write(b"AutoCAD Binary DXF\r\n\x1a\x00garbage")
        handle.close()
        with self.assertRaises(DxfError) as ctx:
            read_dxf(Path(handle.name))
        self.assertIn("ASCII", str(ctx.exception))

    def test_missing_entities_section_raises(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        path = _write(build_dxf([], include_entities=False))
        with self.assertRaises(DxfError) as ctx:
            read_dxf(path)
        self.assertIn("ENTITIES", str(ctx.exception))

    def test_missing_file_raises(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        with self.assertRaises(DxfError):
            read_dxf(SAMPLE_PLATE.parent / "does-not-exist.dxf")

    def test_units_inch_scale(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(build_dxf([line(0, 0, 1, 0)], insunits=1))
        doc = read_dxf(path)
        self.assertEqual(doc.units, "inch")
        self.assertAlmostEqual(doc.unit_scale, 25.4)

    def test_insert_and_unknown_entities_recorded_as_warnings(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(build_dxf([insert("BOLT_M8"), line(0, 0, 5, 0)]))
        doc = read_dxf(path)
        types = [e.type for e in doc.entities]
        self.assertEqual(types, ["LINE"])
        joined = " | ".join(warning.message for warning in doc.warnings)
        self.assertIn("INSERT", joined)
        self.assertIn("BOLT_M8", joined)

    def test_warnings_carry_stable_codes_and_ascii_english(self) -> None:
        """Optional-1：解析层告警同样按 code + 英文模板结构化（PDF 侧不再出现中文残片）。"""
        from cad_quote.dxf import read_dxf

        path = _write(build_dxf([insert("BOLT_M8"), line(0, 0, 5, 0), ["0", "SPLINE", "8", "0"]]))
        doc = read_dxf(path)
        codes = [warning.code for warning in doc.warnings]
        self.assertIn("insert_not_expanded", codes)
        self.assertIn("unsupported_entities", codes)
        for warning in doc.warnings:
            self.assertTrue(warning.message_en.isascii(), warning.message_en)
            self.assertTrue(warning.message_en.strip(), warning.message_en)
        insert_warning = next(w for w in doc.warnings if w.code == "insert_not_expanded")
        self.assertIn("BOLT_M8", insert_warning.message_en)

    def test_invalid_circle_radius_raises(self) -> None:
        from cad_quote.dxf import DxfError, read_dxf

        path = _write(build_dxf([circle(0, 0, 0)]))
        with self.assertRaises(DxfError) as ctx:
            read_dxf(path)
        self.assertIn("半径", str(ctx.exception))

    def test_arc_sweep_wraps_when_end_below_start(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(
            build_dxf(
                [
                    [
                        "0", "ARC", "8", "OUTLINE",
                        "10", "0.0", "20", "0.0", "40", "10.0",
                        "50", "350.0", "51", "10.0",
                    ]
                ]
            )
        )
        doc = read_dxf(path)
        arc_entity = doc.entities[0]
        # 350° → 10° 逆时针跨 20°，不得算成 -340°
        self.assertAlmostEqual(arc_entity.attrs["sweep_deg"], 20.0)

    def test_entities_keep_input_order(self) -> None:
        from cad_quote.dxf import read_dxf

        doc = read_dxf(SAMPLE_BRACKET)
        self.assertEqual(
            [e.type for e in doc.entities],
            ["LINE", "LINE", "ARC", "LWPOLYLINE", "LWPOLYLINE", "CIRCLE"],
        )
        self.assertEqual([e.index for e in doc.entities], list(range(len(doc.entities))))

    def test_arc_with_identical_angles_has_zero_sweep(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(
            build_dxf(
                [
                    [
                        "0", "ARC", "8", "OUTLINE",
                        "10", "0.0", "20", "0.0", "40", "10.0",
                        "50", "45.0", "51", "45.0",
                    ]
                ]
            )
        )
        doc = read_dxf(path)
        arc_entity = doc.entities[0]
        # 起止角相同 = 退化圆弧（长度 0），不得扩成 360° 整圆
        self.assertAlmostEqual(arc_entity.attrs["sweep_deg"], 0.0)
        self.assertTrue(
            any("ARC" in warning.message and "起止角" in warning.message for warning in doc.warnings),
            doc.warnings,
        )

    def test_bulge_zero_variants_are_not_flagged(self) -> None:
        from cad_quote.dxf import read_dxf

        for bulge in ("0", "0.0", "0.00", "0e0"):
            with self.subTest(bulge=bulge):
                path = _write(
                    build_dxf(
                        [
                            [
                                "0", "LWPOLYLINE", "8", "OUTLINE", "90", "3", "70", "1",
                                "10", "0.0", "20", "0.0", "42", bulge,
                                "10", "10.0", "20", "0.0", "42", bulge,
                                "10", "10.0", "20", "10.0", "42", bulge,
                            ]
                        ]
                    )
                )
                doc = read_dxf(path)
                self.assertFalse(
                    any("bulge" in warning.message for warning in doc.warnings),
                    doc.warnings,
                )

    def test_non_zero_bulge_still_warns(self) -> None:
        from cad_quote.dxf import read_dxf

        path = _write(
            build_dxf(
                [
                    [
                        "0", "LWPOLYLINE", "8", "OUTLINE", "90", "3", "70", "1",
                        "10", "0.0", "20", "0.0", "42", "0.5",
                        "10", "10.0", "20", "0.0",
                        "10", "10.0", "20", "10.0",
                    ]
                ]
            )
        )
        doc = read_dxf(path)
        self.assertTrue(any("bulge" in warning.message for warning in doc.warnings), doc.warnings)


if __name__ == "__main__":
    unittest.main()