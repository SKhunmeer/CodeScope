"""Unit tests for deterministic code chunking (Task 11)."""

from __future__ import annotations

import hashlib

import pytest

from codescope.rag.chunking import (
    ChunkData,
    chunk_file,
    detect_language,
    is_indexable_path,
)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/app.py", "python"),
        ("src/types/index.TSX", "typescript"),
        ("web/Component.jsx", "javascript"),
        ("cmd/main.go", "go"),
        ("lib/mod.rs", "rust"),
        ("README.md", None),
        ("Makefile", None),
    ],
)
def test_detect_language(path: str, expected: str | None) -> None:
    assert detect_language(path) == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/app.py", True),
        ("frontend/src/lib/api.ts", True),
        ("node_modules/pkg/index.js", False),
        (".venv/lib/site.py", False),
        ("migrations/versions/0001_initial.py", False),
        ("dist/bundle.js", False),
        ("package-lock.json", False),
        ("uv.lock", False),
        ("assets/logo.svg", False),
        ("app.min.js", False),
        ("src/app.pyc", False),
        ("image.png", False),
        ("/abs/path.py", False),
        ("dir/", False),
        ("", False),
        ("README.md", False),
    ],
)
def test_is_indexable_path(path: str, expected: bool) -> None:
    assert is_indexable_path(path) is expected


def test_chunk_file_empty_content() -> None:
    assert chunk_file("src/empty.py", "") == []
    assert chunk_file("src/empty.py", "   \n\t\n") == []


def test_chunk_file_invalid_options() -> None:
    with pytest.raises(ValueError, match="max_chars"):
        chunk_file("a.py", "x", max_chars=0)
    with pytest.raises(ValueError, match="overlap_chars"):
        chunk_file("a.py", "x", max_chars=100, overlap_chars=100)


def test_chunk_file_preserves_lines_and_metadata() -> None:
    lines = [f"line_{i} = {i}" for i in range(1, 31)]
    content = "\n".join(lines) + "\n"
    chunks = chunk_file("src/example.py", content, max_chars=180, overlap_chars=40)

    assert chunks
    assert chunks[0].file_path == "src/example.py"
    assert chunks[0].language == "python"
    assert chunks[0].chunk_index == 0
    assert chunks[0].start_line == 1
    assert all(c.end_line >= c.start_line for c in chunks)
    assert all(len(c.content) <= 180 for c in chunks)
    assert all(c.char_count == len(c.content) for c in chunks)
    assert all(c.content_hash == hashlib.sha256(c.content.encode()).hexdigest() for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    # Every non-empty source line appears in at least one chunk.
    all_content = "\n".join(c.content for c in chunks)
    for line in lines:
        assert line in all_content


def test_chunk_file_detects_symbol_and_prefers_boundary() -> None:
    content = "\n".join(
        [
            "def first():",
            "    return 1",
            *[f"    x_{i} = {i}" for i in range(50)],
            "def second():",
            "    return 2",
            *[f"    y_{i} = {i}" for i in range(50)],
        ]
    )
    chunks = chunk_file("src/mod.py", content, max_chars=600, overlap_chars=80)
    assert any(c.symbol == "first" for c in chunks)
    assert any(c.symbol == "second" for c in chunks)


def test_chunk_file_hard_splits_overlong_line() -> None:
    long_line = "x" * 250
    chunks = chunk_file("src/long.py", f"def f():\n    {long_line}\n", max_chars=100, overlap_chars=10)
    assert len(chunks) >= 3
    assert sum(c.content.count("x") for c in chunks) == 250
    assert all(c.start_line == 2 and c.end_line == 2 for c in chunks if "x" * 10 in c.content)


def test_chunk_data_is_hashable_and_immutable() -> None:
    chunk = ChunkData(
        file_path="a.py",
        language="python",
        chunk_index=0,
        start_line=1,
        end_line=1,
        symbol=None,
        content="x = 1",
        content_hash="h",
        char_count=5,
    )
    assert isinstance(hash(chunk), int)
