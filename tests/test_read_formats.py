"""The read tool extracts structured documents to windowed text lines."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from nova.tools.file_ledger import clear_for_tests, ledger_entry
from nova.tools.read import read as read_tool


@pytest.fixture(autouse=True)
def _clean_ledger():
    """The ledger is process-global; no test may inherit another's entries."""
    clear_for_tests()
    yield
    clear_for_tests()


def _pdf_bytes(page_texts: list[str | None]) -> bytes:
    """Build a minimal multi-page PDF by hand (no reportlab in this repo)."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
    ]
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(page_texts)))
    objects.append(
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_texts)} >>".encode()
    )
    font_id = 3 + 2 * len(page_texts)
    for i, text in enumerate(page_texts):
        page_id = 3 + 2 * i
        content_id = page_id + 1
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Contents {content_id} 0 R "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>"
            ).encode()
        )
        stream = b""
        if text:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(")
            stream = (f"BT /F1 24 Tf 100 700 Td ({escaped}) Tj ET").encode()
        objects.append(
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def _make_sparse_pdf(path: Path) -> None:
    with open(path, "wb") as handle:
        handle.write(b"%PDF-1.4\n")
        handle.truncate(10 * 1024 * 1024 + 1)


# -- ipynb -------------------------------------------------------------------


def _notebook() -> dict:
    return {
        "cells": [
            {
                "cell_type": "markdown",
                "source": ["# Title\n", "Some prose."],
            },
            {
                "cell_type": "code",
                "source": ["print('hi')"],
                "outputs": [
                    {"output_type": "stream", "name": "stdout", "text": ["hi\n"]},
                    {
                        "output_type": "execute_result",
                        "data": {"text/plain": ["42"]},
                        "metadata": {},
                    },
                ],
            },
            {
                "cell_type": "code",
                "source": ["raise ValueError('boom')"],
                "outputs": [
                    {
                        "output_type": "error",
                        "ename": "ValueError",
                        "evalue": "boom",
                        "traceback": [
                            "Traceback (most recent call last):",
                            "ValueError: boom",
                        ],
                    }
                ],
            },
            {
                "cell_type": "code",
                "source": ["plot()"],
                "outputs": [
                    {
                        "output_type": "display_data",
                        "data": {"image/png": base64.b64encode(b"PNGDATA").decode()},
                        "metadata": {},
                    }
                ],
            },
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }


@pytest.mark.asyncio
async def test_read_ipynb_cells_and_outputs(tmp_path: Path) -> None:
    target = _write(tmp_path / "nb.ipynb", json.dumps(_notebook()).encode())

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "# Title" in result.content
    assert "Some prose." in result.content
    assert "```python" in result.content
    assert "print('hi')" in result.content
    assert "hi" in result.content
    assert "42" in result.content
    assert "ValueError: boom" in result.content
    assert "[image output: image/png, 7 bytes]" in result.content
    assert ledger_entry(target) is not None
    assert ledger_entry(target).complete


@pytest.mark.asyncio
async def test_read_ipynb_bad_json_is_an_error(tmp_path: Path) -> None:
    target = _write(tmp_path / "bad.ipynb", b"{not json")

    result = await read_tool(filePath=str(target))

    assert not result.success
    assert "Invalid notebook JSON" in result.content


# -- pdf ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_pdf_pages_and_no_text_page(tmp_path: Path) -> None:
    target = _write(
        tmp_path / "doc.pdf",
        _pdf_bytes(["Hello Page One", None]),
    )

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "--- page 1 ---" in result.content
    assert "Hello Page One" in result.content
    assert "--- page 2 ---" in result.content
    assert "(no extractable text on page 2)" in result.content


@pytest.mark.asyncio
async def test_read_pdf_offset_limit_window(tmp_path: Path) -> None:
    target = _write(tmp_path / "doc.pdf", _pdf_bytes(["Alpha", "Beta", "Gamma"]))

    result = await read_tool(filePath=str(target), offset=3, limit=3)

    assert result.success, result.content
    lines = result.content.splitlines()
    assert lines[0].strip().startswith("3\t")
    assert "page 2" in lines[0]
    assert "Beta" in lines[1]
    assert "--- page 3 ---" in lines[2]


# -- docx --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_docx_paragraphs_and_tables_interleaved(
    tmp_path: Path,
) -> None:
    from docx import Document

    document = Document()
    document.add_paragraph("First para")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "A1"
    table.cell(0, 1).text = "B1"
    table.cell(1, 0).text = "A2"
    table.cell(1, 1).text = "B2"
    document.add_paragraph("Last para")
    target = tmp_path / "doc.docx"
    document.save(str(target))

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert result.content.index("First para") < result.content.index("A1 | B1")
    assert result.content.index("A2 | B2") < result.content.index("Last para")


# -- xlsx --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_xlsx_sheets_and_trimmed_rows(tmp_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["name", "count", None])
    sheet.append(["widgets", 42, None])
    other = workbook.create_sheet("Other")
    other.append(["second sheet cell"])
    target = tmp_path / "book.xlsx"
    workbook.save(str(target))

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "## Sheet: Data" in result.content
    assert "## Sheet: Other" in result.content
    assert "name | count\n" in result.content.replace("\t", "\t")
    assert "widgets | 42" in result.content
    assert "second sheet cell" in result.content


# -- pptx --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_pptx_text_boxes_and_notes(tmp_path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box1 = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    box1.text_frame.text = "Title Box"
    box2 = slide.shapes.add_textbox(Inches(1), Inches(3), Inches(2), Inches(1))
    box2.text_frame.text = "Body Box"
    slide.notes_slide.notes_text_frame.text = "Speaker note here"
    target = tmp_path / "deck.pptx"
    presentation.save(str(target))

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "## Slide 1" in result.content
    assert "Title Box" in result.content
    assert "Body Box" in result.content
    assert "Notes: Speaker note here" in result.content
    assert result.content.index("Title Box") < result.content.index("Body Box")


# -- binary / limits ---------------------------------------------------------


@pytest.mark.asyncio
async def test_read_zip_is_one_binary_line(tmp_path: Path) -> None:
    target = _write(tmp_path / "archive.zip", b"PK\x03\x04 secret-bytes")

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "Binary file (application/zip," in result.content
    assert "not read as text" in result.content
    assert "secret-bytes" not in result.content


@pytest.mark.asyncio
async def test_read_oversize_pdf_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "big.pdf"
    _make_sparse_pdf(target)

    result = await read_tool(filePath=str(target))

    assert not result.success
    assert "too large" in result.content


@pytest.mark.asyncio
async def test_read_oversize_extraction_is_capped_with_note(
    tmp_path: Path,
) -> None:
    cell = {
        "cell_type": "markdown",
        "source": "\n".join("x" * 100 for _ in range(3000)),
    }
    target = _write(
        tmp_path / "big.ipynb",
        json.dumps({"cells": [cell]}).encode(),
    )

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "... (truncated, total ~" in result.content
    assert "narrow with offset/limit" in result.content
    # 200k chars of text plus a ~7-char line-number prefix per line.
    assert len(result.content) < 220_000
