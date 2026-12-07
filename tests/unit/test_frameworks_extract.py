"""Unit tests for pipelines.frameworks.extract."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from pipelines.frameworks.extract import (
    compute_hash,
    extract_text,
    extract_text_from_doc,
    extract_text_from_docx,
    extract_text_from_html,
    format_file_size,
)


def test_compute_hash_and_format_file_size(tmp_path: Path) -> None:
    p = tmp_path / "sample.txt"
    p.write_bytes(b"hello world")
    assert compute_hash(p) == "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"
    assert format_file_size(512) == "512 B"
    assert format_file_size(2048) == "2.0 KB"
    assert format_file_size(2 * 1024 * 1024) == "2.0 MB"


def test_extract_text_txt_md_and_html(tmp_path: Path) -> None:
    txt = tmp_path / "std.md"
    txt.write_text("# Heading\nBody", encoding="utf-8")
    assert extract_text(txt) == "# Heading\nBody"

    html = tmp_path / "std.html"
    html.write_text(
        "<html><head><style>.x{}</style><script>alert(1)</script></head>"
        "<body><h1>Title</h1><p>Line&nbsp;one</p><div>Line two</div></body></html>",
        encoding="utf-8",
    )
    extracted = extract_text_from_html(html)
    assert "Title" in extracted
    assert "Line one" in extracted
    assert "Line two" in extracted
    assert "alert(1)" not in extracted
    assert extract_text(html) == extracted


def test_extract_text_from_docx_zip_fallback_and_doc(tmp_path: Path) -> None:
    docx_path = tmp_path / "sample.docx"
    with zipfile.ZipFile(docx_path, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:t>Article 21</w:t></w:p></w:body></w:document>")
    assert "Article 21" in extract_text_from_docx(docx_path)
    assert "Article 21" in extract_text(docx_path)

    doc_path = tmp_path / "legacy.doc"
    doc_path.write_bytes(b"\x00\x01Short\x00\x02This is a readable legacy requirement line\x00\x03")
    assert "This is a readable legacy requirement line" in extract_text_from_doc(doc_path)
    assert "This is a readable legacy requirement line" in extract_text(doc_path)


def test_extract_text_unsupported_suffix_raises(tmp_path: Path) -> None:
    bad = tmp_path / "archive.bin"
    bad.write_bytes(b"123")
    with pytest.raises(ValueError, match="Unsupported source format"):
        extract_text(bad)
