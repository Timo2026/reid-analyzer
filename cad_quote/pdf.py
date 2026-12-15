"""零依赖 PDF 1.4 写入器 + 报价单 PDF 渲染。

只使用内置 Base-14 字体（Helvetica / Helvetica-Bold），因此正文为 ASCII：
中文材料名/工序名以英文名或编码呈现，中文完整口径见 Markdown 报价单。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

__all__ = ["A4_WIDTH", "A4_HEIGHT", "SimplePdf", "render_pdf"]

A4_WIDTH = 595.28
A4_HEIGHT = 841.89


def _drop_non_ascii(text: str) -> str:
    """丢弃非 ASCII 字符并压缩空白，保留可读的英文/数值片段。"""
    kept = "".join(char if 32 <= ord(char) <= 126 else " " for char in text)
    return " ".join(kept.split())


def _sanitize(text: str) -> str:
    """把任意文本压成可写进 PDF 字面量的 ASCII。"""
    out: list[str] = []
    for char in text:
        code = ord(char)
        if char in ("\\", "(", ")"):
            out.append("\\" + char)
        elif 32 <= code <= 126:
            out.append(char)
        else:
            out.append("?")
    return "".join(out)


class SimplePdf:
    """极简多页 PDF 写入器：每行绝对定位，自动分页。"""

    def __init__(
        self,
        *,
        page_width: float = A4_WIDTH,
        page_height: float = A4_HEIGHT,
        margin: float = 50.0,
        font_size: float = 10.0,
        leading: float = 14.0,
    ) -> None:
        self.page_width = page_width
        self.page_height = page_height
        self.margin = margin
        self.font_size = font_size
        self.leading = leading
        self._pages: list[list[tuple[str, str, float, float]]] = [[]]
        self._cursor_y = page_height - margin

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def _wrap(self, text: str, size: float) -> list[str]:
        max_chars = max(10, int((self.page_width - 2 * self.margin) / (size * 0.5)))
        if len(text) <= max_chars:
            return [text]
        words = text.split(" ")
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if len(candidate) <= max_chars:
                current = candidate
                continue
            if current:
                lines.append(current)
            while len(word) > max_chars:
                lines.append(word[:max_chars])
                word = word[max_chars:]
            current = word
        if current:
            lines.append(current)
        return lines or [""]

    def add(self, text: str, *, size: float | None = None, bold: bool = False) -> None:
        size = size or self.font_size
        font = "F2" if bold else "F1"
        for wrapped in self._wrap(_sanitize(text), size):
            step = self.leading if size <= self.font_size else size * 1.5
            if self._cursor_y < self.margin + step:
                self._pages.append([])
                self._cursor_y = self.page_height - self.margin
            self._cursor_y -= step
            self._pages[-1].append((wrapped, font, size, self._cursor_y))

    def _content_stream(self, lines: Sequence[tuple[str, str, float, float]]) -> str:
        parts: list[str] = []
        for text, font, size, y in lines:
            parts.append(
                f"BT /{font} {size:.2f} Tf 1 0 0 1 {self.margin:.2f} {y:.2f} Tm ({text}) Tj ET"
            )
        return "\n".join(parts) + ("\n" if parts else "")

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        objects: list[bytes] = []

        def add_object(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog_num = add_object(b"")
        pages_num = add_object(b"")
        font_regular = add_object(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        )
        font_bold = add_object(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
        )

        page_numbers: list[int] = []
        for lines in self._pages:
            content = self._content_stream(lines).encode("latin-1", "replace")
            content_num = add_object(
                b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
            )
            page_body = (
                f"<< /Type /Page /Parent {pages_num} 0 R "
                f"/MediaBox [0 0 {self.page_width:.2f} {self.page_height:.2f}] "
                f"/Resources << /Font << /F1 {font_regular} 0 R /F2 {font_bold} 0 R >> >> "
                f"/Contents {content_num} 0 R >>"
            )
            page_numbers.append(add_object(page_body.encode("ascii")))

        kids = " ".join(f"{number} 0 R" for number in page_numbers)
        objects[pages_num - 1] = (
            f"<< /Type /Pages /Kids [{kids}] /Count {len(page_numbers)} >>"
        ).encode("ascii")
        objects[catalog_num - 1] = (
            f"<< /Type /Catalog /Pages {pages_num} 0 R >>"
        ).encode("ascii")

        buffer = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(buffer))
            buffer += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        xref_offset = len(buffer)
        buffer += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
        buffer += b"0000000000 65535 f \n"
        for offset in offsets:
            buffer += f"{offset:010d} 00000 n \n".encode("ascii")
        buffer += (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_num} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")

        target.write_bytes(bytes(buffer))
        return target


def render_pdf(quote: dict[str, Any], path: str | Path) -> Path:
    """把报价单渲染为 A4 PDF（英文标签 + 数值）。"""
    source = quote["source"]
    features = quote["features"]
    material = quote["material"]
    totals = quote["totals"]
    currency = totals.get("currency", "CNY")

    pdf = SimplePdf()
    pdf.add(f"CAD QUOTE - {source.get('file_name', 'drawing')}", size=16.0, bold=True)
    pdf.add("")
    pdf.add(f"Source: {source.get('path', '-')}")
    pdf.add(
        f"DXF version: {source.get('dxf_version', '-')}    Units: {source.get('units', '-')}"
    )
    pdf.add(f"Generated at: {quote.get('generated_at', '-')}    Schema: {quote.get('schema', '-')}")
    pdf.add("")

    pdf.add("FEATURE SUMMARY", bold=True)
    for entity_type, count in sorted(features.get("counts", {}).items()):
        pdf.add(f"  {entity_type}: {count}")
    pdf.add(f"  Cut length: {features.get('cut_length_mm', 0.0):.3f} mm")
    pdf.add(f"  Closed profile area: {features.get('closed_area_mm2', 0.0):.3f} mm2")
    pdf.add(f"  Hole area: {features.get('hole_area_mm2', 0.0):.3f} mm2")
    pdf.add(f"  Net material area: {features.get('net_material_area_mm2', 0.0):.3f} mm2")
    bbox = features.get("bbox_mm")
    if bbox:
        pdf.add(
            f"  Bounding box: ({bbox[0]:.2f}, {bbox[1]:.2f}) - ({bbox[2]:.2f}, {bbox[3]:.2f}) mm"
        )
    pdf.add("")

    pdf.add("MATERIAL COST", bold=True)
    pdf.add(f"  Material: {material.get('material_id', '-')} ({material.get('name_en', '-')})")
    pdf.add(
        f"  Usage: {material.get('usage_quantity', 0.0):.3f} kg    "
        f"Unit price: {material.get('unit_price', 0.0):.2f} {currency}/{material.get('price_unit', 'kg')}"
    )
    pdf.add(f"  Amount: {material.get('amount', 0.0):.2f} {currency}")
    basis = material.get("usage_basis") or {}
    if material.get("form") == "plate":
        pdf.add(
            "  Usage basis: net area {net_area_m2:.6f} m2 x thickness {thickness_mm:.1f} mm "
            "x density {density_kg_per_m3:.1f} kg/m3 x (1 + scrap {scrap_rate:.2f})".format(
                scrap_rate=material.get("scrap_rate", 0.0), **{k: float(v) for k, v in basis.items()}
            )
        )
    else:
        pdf.add(
            "  Usage basis: cut length {cut_length_m:.6f} m x linear density "
            "{linear_density_kg_per_m:.2f} kg/m x (1 + scrap {scrap_rate:.2f})".format(
                scrap_rate=material.get("scrap_rate", 0.0), **{k: float(v) for k, v in basis.items()}
            )
        )
    pdf.add("")

    pdf.add("LABOR", bold=True)
    for line in quote.get("labor", []):
        pdf.add(
            f"  {line.get('process_name_en', line.get('process_id', '-'))}: "
            f"{line.get('quantity', 0.0):.3f} {line.get('quantity_unit', '')} x "
            f"{line.get('norm_hours_per_unit', 0.0):.4f} h = {line.get('hours', 0.0):.4f} h x "
            f"{line.get('hourly_rate', 0.0):.2f} = {line.get('amount', 0.0):.2f} {currency}"
        )
    pdf.add("")

    pdf.add("TOTALS", bold=True)
    pdf.add(f"  Material: {totals['material_cost']:.2f} {currency}")
    pdf.add(f"  Labor: {totals['labor_cost']:.2f} {currency}")
    pdf.add(f"  Subtotal: {totals['subtotal']:.2f} {currency}")
    pdf.add(f"  Tax ({totals['tax_rate'] * 100:.0f}%): {totals['tax']:.2f} {currency}")
    pdf.add(f"  Total: {totals['total']:.2f} {currency}")
    pdf.add("")

    pdf.add("NOTES", bold=True)
    notes_en = quote.get("notes_en") or []
    for note in notes_en:
        pdf.add(f"  - {note}")
    # 其余备注（动态告警 / 调用方补充）在 PDF 中只保留可读的 ASCII 片段，
    # 非 ASCII 内容统一汇总为一行指向 Markdown，避免正文出现成片的「?」。
    omitted = 0
    for note in quote.get("notes", [])[len(notes_en):]:
        fragment = _drop_non_ascii(str(note))
        if sum(char.isalpha() for char in fragment) >= 2:
            pdf.add(f"  - {fragment}")
        else:
            omitted += 1
    if omitted:
        pdf.add(
            f"  - {omitted} localized note(s) omitted from the PDF; "
            "see the Markdown quote for the full text."
        )

    return pdf.save(path)