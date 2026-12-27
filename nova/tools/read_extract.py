"""Structured-document extraction for the ``read`` tool.

Supported formats (.ipynb/.pdf/.docx/.xlsx/.xlsm/.pptx) are converted to
plain lines so the caller can apply the usual offset/limit window. Heavy
third-party parsers are imported lazily inside each extractor; a missing
dependency raises ``ImportError`` and the caller falls back to a binary
placeholder line.

Not implemented in v1: .odt/.ods/.odp/.epub/.rtf (reported as binary),
scanned-PDF OCR, and images embedded in documents.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from io import BytesIO
from pathlib import Path

MAX_FORMAT_BYTES = 10 * 1024 * 1024
MAX_EXTRACT_CHARS = 200_000
XLSX_MAX_ROWS_PER_SHEET = 500

STRUCTURED_SUFFIXES = frozenset({".ipynb", ".pdf", ".docx", ".xlsx", ".xlsm", ".pptx"})

#: Suffixes that are known binary (or structured but unimplemented in v1).
BINARY_SUFFIXES = {
    ".zip": "application/zip",
    ".tar": "application/x-tar",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
    ".bz2": "application/x-bzip2",
    ".xz": "application/x-xz",
    ".7z": "application/x-7z-compressed",
    ".rar": "application/vnd.rar",
    ".jar": "application/java-archive",
    ".war": "application/java-archive",
    ".ear": "application/java-archive",
    ".exe": "application/x-msdownload",
    ".dll": "application/x-msdownload",
    ".so": "application/x-sharedlib",
    ".dylib": "application/x-mach-binary",
    ".wasm": "application/wasm",
    ".class": "application/java-vm",
    ".bin": "application/octet-stream",
    ".dat": "application/octet-stream",
    ".deb": "application/vnd.debian.binary-package",
    ".rpm": "application/x-rpm",
    ".dmg": "application/x-apple-diskimage",
    ".iso": "application/x-iso9660-image",
    ".img": "application/octet-stream",
    ".elf": "application/x-executable",
    ".o": "application/x-object",
    ".a": "application/x-archive",
    ".pyc": "application/x-bytecode",
    ".whl": "application/zip",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".epub": "application/epub+zip",
    ".rtf": "application/rtf",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def binary_line(suffix: str, size: int, *, missing_dep: str | None = None) -> str:
    """Return the one-line placeholder for a file not read as text.

    Args:
        suffix: Lowercased file suffix (with dot).
        size: File size in bytes.
        missing_dep: Parser package name when a library is unavailable.

    Returns:
        The placeholder line.
    """
    kind = BINARY_SUFFIXES.get(suffix, suffix.lstrip(".") or "binary")
    line = f"Binary file ({kind}, {size} bytes) — not read as text"
    if missing_dep is not None:
        line += f" (missing dependency: {missing_dep})"
    return line


def _join_text(value: object) -> str:
    """Join an ipynb source/output field (str or list of str) to text."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(str(part) for part in value)
    return ""


def _image_line(mime: str, payload: object) -> str:
    """Render one image-output placeholder without emitting the image."""
    text = _join_text(payload)
    try:
        size = len(base64.b64decode(text, validate=False))
    except (binascii.Error, ValueError):
        size = len(text)
    return f"[image output: {mime}, {size} bytes]"


def _ipynb_lines(data: bytes) -> list[str]:
    try:
        notebook = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid notebook JSON: {exc}") from exc
    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list):
        raise ValueError("Invalid notebook JSON: missing 'cells' list")
    lines: list[str] = []
    for cell in notebook["cells"]:
        if not isinstance(cell, dict):
            continue
        cell_type = cell.get("cell_type")
        source = _join_text(cell.get("source", ""))
        if cell_type == "code":
            lines.append("```python")
            lines.extend(source.splitlines())
            lines.append("```")
            for output in cell.get("outputs") or []:
                if not isinstance(output, dict):
                    continue
                otype = output.get("output_type")
                if otype == "stream":
                    lines.extend(_join_text(output.get("text", "")).splitlines())
                elif otype == "error":
                    ename = str(output.get("ename", "Error"))
                    evalue = str(output.get("evalue", ""))
                    lines.append(f"{ename}: {evalue}" if evalue else ename)
                    traceback = output.get("traceback") or []
                    if traceback:
                        last = _ANSI_RE.sub("", str(traceback[-1])).strip()
                        if last and last != f"{ename}: {evalue}":
                            lines.append(last)
                elif otype in ("execute_result", "display_data"):
                    rich = output.get("data") or {}
                    image_mime = next((k for k in rich if k.startswith("image/")), None)
                    if image_mime is not None:
                        lines.append(_image_line(image_mime, rich[image_mime]))
                    elif "text/plain" in rich:
                        lines.extend(_join_text(rich["text/plain"]).splitlines())
        else:
            lines.extend(source.splitlines())
    return lines


def _pdf_lines(data: bytes) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    lines: list[str] = []
    for number, page in enumerate(reader.pages, start=1):
        lines.append(f"--- page {number} ---")
        text = page.extract_text() or ""
        if text.strip():
            lines.extend(text.splitlines())
        else:
            lines.append(f"(no extractable text on page {number})")
    return lines


def _docx_lines(data: bytes) -> list[str]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(BytesIO(data))
    lines: list[str] = []
    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            text = Paragraph(child, document).text
            if text:
                lines.extend(text.splitlines())
        elif child.tag.endswith("}tbl"):
            for row in Table(child, document).rows:
                cells = [" ".join(cell.text.splitlines()).strip() for cell in row.cells]
                lines.append(" | ".join(cells))
    return lines


def _xlsx_lines(data: bytes) -> list[str]:
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    lines: list[str] = []
    try:
        for sheet in workbook.worksheets:
            lines.append(f"## Sheet: {sheet.title}")
            emitted = 0
            for row in sheet.iter_rows(values_only=True):
                values = list(row)
                while values and values[-1] is None:
                    values.pop()
                if not values:
                    continue
                if emitted >= XLSX_MAX_ROWS_PER_SHEET:
                    lines.append(
                        f"... (sheet truncated at {XLSX_MAX_ROWS_PER_SHEET} rows)"
                    )
                    break
                lines.append(" | ".join("" if v is None else str(v) for v in values))
                emitted += 1
    finally:
        workbook.close()
    return lines


def _pptx_lines(data: bytes) -> list[str]:
    from pptx import Presentation

    presentation = Presentation(BytesIO(data))
    lines: list[str] = []
    for number, slide in enumerate(presentation.slides, start=1):
        lines.append(f"## Slide {number}")
        for shape in slide.shapes:
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [
                        " ".join(cell.text.splitlines()).strip() for cell in row.cells
                    ]
                    lines.append(" | ".join(cells))
            elif shape.has_text_frame:
                text = shape.text
                if text and text.strip():
                    lines.extend(text.splitlines())
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text
            if notes and notes.strip():
                note_lines = notes.strip().splitlines()
                lines.append(f"Notes: {note_lines[0]}")
                lines.extend(note_lines[1:])
    return lines


_EXTRACTORS = {
    ".ipynb": _ipynb_lines,
    ".pdf": _pdf_lines,
    ".docx": _docx_lines,
    ".xlsx": _xlsx_lines,
    ".xlsm": _xlsx_lines,
    ".pptx": _pptx_lines,
}

#: Import name reported when a parser library is unavailable, per suffix.
_MISSING_DEP = {
    ".pdf": "pypdf",
    ".docx": "python-docx",
    ".xlsx": "openpyxl",
    ".xlsm": "openpyxl",
    ".pptx": "python-pptx",
}


def extract_lines(path: Path, data: bytes) -> list[str]:
    """Extract plain-text lines from a structured document.

    Args:
        path: Path whose suffix selects the extractor.
        data: Raw file bytes.

    Returns:
        Extracted lines, without line numbers.

    Raises:
        ValueError: The document is corrupt or unparseable.
        ImportError: The parser library for the format is not installed.
    """
    extractor = _EXTRACTORS[path.suffix.lower()]
    return extractor(data)


def missing_dep_name(suffix: str) -> str:
    """Return the package name to blame for a missing parser library.

    Args:
        suffix: Lowercased file suffix (with dot).

    Returns:
        Package name such as ``pypdf``.
    """
    return _MISSING_DEP.get(suffix, suffix.lstrip("."))
