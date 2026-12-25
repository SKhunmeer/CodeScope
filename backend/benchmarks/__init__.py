"""Reproducible performance benchmarks and RAG evaluation harness (Task 13).

This package is deliberately outside ``src/codescope``: it is never imported
by application code, API routers, or workers. Scripts here use real
PostgreSQL/pgvector and Redis when available, with deterministic local test
doubles in place of paid GitHub, embedding, and LLM APIs.
"""
