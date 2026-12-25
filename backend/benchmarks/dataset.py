"""Load and validate the reproducible RAG evaluation dataset (Task 13)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.common import DATA_DIR, read_json

DATASET_PATH = DATA_DIR / "rag_eval_dataset.json"


@dataclass(frozen=True, slots=True)
class CorpusChunk:
    id: str
    path: str
    language: str
    content: str


@dataclass(frozen=True, slots=True)
class EvalQuery:
    id: str
    query: str
    relevant_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class RagEvalDataset:
    name: str
    description: str
    corpus: tuple[CorpusChunk, ...]
    queries: tuple[EvalQuery, ...]

    @property
    def corpus_size(self) -> int:
        return len(self.corpus)

    @property
    def query_count(self) -> int:
        return len(self.queries)

    @property
    def graded_relevance_count(self) -> int:
        return sum(len(q.relevant_ids) for q in self.queries)


def load_dataset(path: Path = DATASET_PATH) -> RagEvalDataset:
    """Read and validate the JSON dataset, failing on broken relevance labels."""
    raw: dict[str, Any] = read_json(path)
    corpus = tuple(
        CorpusChunk(
            id=str(item["id"]),
            path=str(item["path"]),
            language=str(item["language"]),
            content=str(item["content"]),
        )
        for item in raw["corpus"]
    )
    ids = {chunk.id for chunk in corpus}
    if len(ids) != len(corpus):
        raise ValueError("dataset corpus contains duplicate ids")
    queries = tuple(
        EvalQuery(
            id=str(item["id"]),
            query=str(item["query"]),
            relevant_ids=frozenset(str(value) for value in item["relevant_ids"]),
        )
        for item in raw["queries"]
    )
    if len({q.id for q in queries}) != len(queries):
        raise ValueError("dataset queries contain duplicate ids")
    for query in queries:
        if not query.relevant_ids:
            raise ValueError(f"query {query.id} has no relevant chunks")
        unknown = query.relevant_ids - ids
        if unknown:
            raise ValueError(f"query {query.id} references unknown corpus ids: {sorted(unknown)}")
    if not corpus or not queries:
        raise ValueError("dataset must contain both corpus chunks and queries")
    return RagEvalDataset(
        name=str(raw["name"]),
        description=str(raw["description"]),
        corpus=corpus,
        queries=queries,
    )
