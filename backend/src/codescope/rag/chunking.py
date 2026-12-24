"""Deterministic code chunking for repository indexing (Task 11).

Design goals:

- Skip files that are binary, generated, vendored, or dependency locks so
  the index holds real source code only.
- Split files on line boundaries into chunks of at most ``max_chars``
  characters with a bounded trailing overlap, so a symbol split across a
  chunk boundary still appears whole in the next chunk.
- Prefer starting a new chunk at a detected symbol boundary (function,
  class, method, interface, type) when the current chunk is already mostly
  full. Symbol detection is a small regex table, not a parser: it is
  deterministic and has no extra dependencies. The chunk's ``symbol`` field
  records the nearest detected symbol at the chunk start when known.
- Long single lines are hard-split at ``max_chars`` so no chunk exceeds
  the limit.

All line numbers are 1-based inclusive file line numbers.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

LANGUAGE_BY_EXTENSION: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".kt": "kotlin",
    ".go": "go",
    ".rb": "ruby",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".php": "php",
    ".swift": "swift",
    ".scala": "scala",
    ".sh": "shell",
    ".bash": "shell",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
    ".scss": "css",
    ".vue": "vue",
}

SKIPPED_EXTENSIONS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".pdf",
        ".zip", ".gz", ".tar", ".tgz", ".bz2", ".xz", ".7z", ".rar",
        ".woff", ".woff2", ".ttf", ".otf", ".eot",
        ".mp3", ".mp4", ".mov", ".avi", ".wav", ".ogg",
        ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a",
        ".pyc", ".pyo", ".class", ".jar", ".war",
        ".lock", ".map", ".min.js", ".min.css", ".snap",
        ".db", ".sqlite", ".pem", ".key", ".crt",
    }
)

SKIPPED_FILENAMES = frozenset(
    {
        "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock",
        "poetry.lock", "cargo.lock", "go.sum", "composer.lock",
        "gemfile.lock", "pipfile.lock", ".ds_store",
    }
)

SKIPPED_PATH_SEGMENTS = frozenset(
    {
        "node_modules", "vendor", "vendors", "dist", "build", "out",
        ".git", ".next", ".venv", "venv", "__pycache__", ".pytest_cache",
        "coverage", "migrations", ".mypy_cache", ".ruff_cache",
        "screenshots", "public",
    }
)

_SYMBOL_PATTERNS = [
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?\("),
    re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:public|private|protected|static|final|abstract|\s)*\s*(?:class|interface|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:public|private|protected|internal)?\s*(?:static\s+)?(?:[\w<>\[\],?\s]+\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{"),
    re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_][A-Za-z0-9_]*[?!]?)"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|interface)\s+([A-Za-z_][A-Za-z0-9_]*)"),
]


@dataclass(frozen=True, slots=True)
class ChunkData:
    """One chunk of a source file ready for embedding."""

    file_path: str
    language: str | None
    chunk_index: int
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    content_hash: str
    char_count: int


def detect_language(path: str) -> str | None:
    lowered = path.lower()
    for suffix, language in sorted(LANGUAGE_BY_EXTENSION.items(), key=lambda item: -len(item[0])):
        if lowered.endswith(suffix):
            return language
    return None


def is_indexable_path(path: str) -> bool:
    """Return True when a repository path is source code worth indexing."""
    normalized = path.replace("\\", "/").strip()
    if not normalized or normalized.startswith("/") or normalized.endswith("/"):
        return False
    lowered = normalized.lower()
    parts = [part.lower() for part in lowered.split("/")]
    if any(part in SKIPPED_PATH_SEGMENTS for part in parts[:-1]):
        return False
    filename = parts[-1]
    if filename in SKIPPED_FILENAMES:
        return False
    if filename.endswith(tuple(sorted(SKIPPED_EXTENSIONS))):
        return False
    if ".min." in filename:
        return False
    return detect_language(lowered) is not None


def _detect_symbol(line: str) -> str | None:
    for pattern in _SYMBOL_PATTERNS:
        match = pattern.match(line)
        if match:
            name = match.group(1)
            if name and len(name) <= 255:
                return name
    return None


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def chunk_file(
    path: str,
    content: str,
    *,
    max_chars: int = 2400,
    overlap_chars: int = 200,
) -> list[ChunkData]:
    """Split one file into bounded line-based chunks.

    Returns an empty list for empty or whitespace-only content. The
    concatenation of chunk contents always covers every line of the file.
    """
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if overlap_chars < 0 or overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be >= 0 and < max_chars")
    if not content.strip():
        return []

    lines = content.splitlines()
    language = detect_language(path)
    chunks: list[ChunkData] = []

    buffer: list[tuple[int, str]] = []
    buffer_chars = 0

    def emit() -> None:
        nonlocal buffer, buffer_chars
        if not buffer:
            return
        text = "\n".join(line for _, line in buffer)
        first_line = buffer[0][0]
        last_line = buffer[-1][0]
        symbol = _detect_symbol(buffer[0][1])
        if symbol is None:
            # Look back within the chunk for the nearest preceding symbol.
            for _, line in buffer:
                found = _detect_symbol(line)
                if found is not None:
                    symbol = found
        chunks.append(
            ChunkData(
                file_path=path,
                language=language,
                chunk_index=len(chunks),
                start_line=first_line,
                end_line=last_line,
                symbol=symbol,
                content=text,
                content_hash=_hash(text),
                char_count=len(text),
            )
        )
        # Build overlap tail from the end of the emitted buffer, never
        # exceeding overlap_chars. Keep at least one line of progress in
        # the next chunk by dropping overlap when buffer is one line long.
        if overlap_chars > 0 and len(buffer) > 1:
            tail: list[tuple[int, str]] = []
            tail_chars = 0
            for line_no, line in reversed(buffer[1:]):
                addition = len(line) + (1 if tail else 0)
                if tail_chars + addition > overlap_chars:
                    break
                tail.insert(0, (line_no, line))
                tail_chars += addition
            buffer = tail
            buffer_chars = sum(len(line) for _, line in buffer) + max(0, len(buffer) - 1)
        else:
            buffer = []
            buffer_chars = 0

    for line_no, line in enumerate(lines, start=1):
        if len(line) > max_chars:
            # Hard-split an overlong line into max_chars pieces.
            if buffer:
                emit()
                # Overlap may have repopulated buffer; clear for the long line.
                buffer = []
                buffer_chars = 0
            for offset in range(0, len(line), max_chars):
                piece = line[offset : offset + max_chars]
                chunks.append(
                    ChunkData(
                        file_path=path,
                        language=language,
                        chunk_index=len(chunks),
                        start_line=line_no,
                        end_line=line_no,
                        symbol=_detect_symbol(piece),
                        content=piece,
                        content_hash=_hash(piece),
                        char_count=len(piece),
                    )
                )
            continue

        addition = len(line) + (1 if buffer else 0)
        is_boundary = _detect_symbol(line) is not None
        if buffer and buffer_chars + addition > max_chars:
            emit()
            # After emit, buffer may contain overlap lines. If overlap plus
            # this line would still exceed max_chars, drop the overlap.
            while buffer and buffer_chars + addition > max_chars:
                buffer.pop(0)
                buffer_chars = sum(len(text) for _, text in buffer) + max(0, len(buffer) - 1)
        elif buffer and is_boundary and buffer_chars >= max_chars // 2 and buffer_chars + addition > max_chars // 2:
            # Prefer a fresh chunk at a symbol boundary when the current
            # chunk is already at least half full.
            emit()
            while buffer and buffer_chars + addition > max_chars:
                buffer.pop(0)
                buffer_chars = sum(len(text) for _, text in buffer) + max(0, len(buffer) - 1)
        buffer.append((line_no, line))
        buffer_chars += addition

    emit()
    return chunks


__all__ = [
    "ChunkData",
    "LANGUAGE_BY_EXTENSION",
    "chunk_file",
    "detect_language",
    "is_indexable_path",
]
