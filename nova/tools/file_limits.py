"""Shared size limits for the text file tools (read/edit/write)."""

from nova.tools.read_extract import MAX_FORMAT_BYTES

#: Plain-text reads/edits/overwrites above this size are refused instead of
#: being pulled fully into memory. Aligned with the structured-format cap.
MAX_TEXT_READ_BYTES = MAX_FORMAT_BYTES
