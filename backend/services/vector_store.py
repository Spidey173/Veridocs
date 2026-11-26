"""
Vector Store for Veridocs:
- PostgreSQL + pgvector: HNSW cosine vector search + GIN full-text search fused with Reciprocal Rank Fusion (RRF).
- Local/SQLite fallback: Dense Fastembed cosine similarity + keyword match fused with Reciprocal Rank Fusion.
"""

import logging
import re
from typing import List, Dict, Any, Optional
import numpy as np
from sqlalchemy import text

from core.config import get_settings, get_model_registry
from core import database
from core.database import get_db
from models.orm import HAS_PGVECTOR

logger = logging.getLogger(__name__)

# Query embedding cache & hybrid search result cache
_QUERY_CACHE: Dict[str, np.ndarray] = {}
_MAX_QUERY_CACHE = 512
_SEARCH_CACHE: Dict[tuple, List[Dict[str, Any]]] = {}
_MAX_SEARCH_CACHE = 256


def get_query_embedding(query: str) -> np.ndarray:
    """Compute and cache L2-normalized embedding for query string."""
    q_norm = " ".join(query.strip().lower().split())
    if q_norm in _QUERY_CACHE:
        return _QUERY_CACHE[q_norm]

    reg = get_model_registry()
    emb = list(reg.embedding_model.embed([q_norm]))[0]
    emb = np.asarray(emb, dtype=np.float32)
    norm = np.linalg.norm(emb)
    if norm > 0:
        emb = emb / norm

    if len(_QUERY_CACHE) >= _MAX_QUERY_CACHE:
        _QUERY_CACHE.pop(next(iter(_QUERY_CACHE)))
    _QUERY_CACHE[q_norm] = emb
    return emb


def compute_rrf(dense_ranked_ids: List[str], sparse_ranked_ids: List[str], k: int = 60) -> Dict[str, float]:
    """
    Reciprocal Rank Fusion (RRF) scoring:
    RRF_score(d) = sum(1 / (k + rank_i))
    """
    scores: Dict[str, float] = {}

    for rank, doc_id in enumerate(dense_ranked_ids):
        scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank + 1))

    for rank, doc_id in enumerate(sparse_ranked_ids):
        scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank + 1))

    return scores


_RERANK_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "what",
        "where",
        "when",
        "who",
        "whom",
        "whose",
        "which",
        "how",
        "why",
        "did",
        "do",
        "does",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "by",
        "from",
        "with",
        "about",
        "this",
        "that",
        "these",
        "those",
        "his",
        "her",
        "their",
        "its",
        "document",
        "agreement",
    }
)


def _tokenize_alnum(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _rerank_candidates(query: str, candidates: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
    """Rerank retrieved candidates using section_path boost, query-term coverage, and optional CrossEncoder."""
    if not candidates:
        return []

    q_terms = _tokenize_alnum(query) - _RERANK_STOPWORDS
    settings = get_settings()

    ce_scores: Optional[List[float]] = None
    if settings.RERANK_ENABLED and len(candidates) > 1:
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            reranker = getattr(_rerank_candidates, "_model", None)
            if reranker is None:
                reranker = TextCrossEncoder(model_name=settings.RERANK_MODEL)
                _rerank_candidates._model = reranker
            passages = [f"{c.get('section_path') or ''} {c.get('text') or c.get('content') or ''}" for c in candidates]
            ce_scores = list(reranker.rerank(query, passages))
        except Exception as e:
            logger.debug(f"CrossEncoder rerank bypassed: {e}")

    scored: List[tuple[float, Dict[str, Any]]] = []
    for idx, c in enumerate(candidates):
        base_rrf = float(c.get("rrf_score") or 0.0)
        dense_sim = float(c.get("relevance_score") or 0.0)
        sec = c.get("section_path") or (c.get("metadata") or {}).get("section_path") or ""
        fname = c.get("source_file") or c.get("filename") or ""
        body = c.get("text") or c.get("content") or ""

        sec_tokens = _tokenize_alnum(sec)
        body_tokens = _tokenize_alnum(body) | _tokenize_alnum(fname)

        sec_boost = 0.0
        body_boost = 0.0
        if q_terms:
            sec_overlap = len(q_terms & sec_tokens) / len(q_terms)
            body_overlap = len(q_terms & body_tokens) / len(q_terms)
            sec_boost = 0.20 * sec_overlap
            body_boost = 0.15 * body_overlap

        ce_boost = 0.0
        if ce_scores is not None and idx < len(ce_scores):
            ce_boost = 0.25 * float(ce_scores[idx])

        total_score = base_rrf * 10.0 + max(0.0, dense_sim) * 0.35 + sec_boost + body_boost + ce_boost
        item = dict(c)
        item["rerank_score"] = round(total_score, 4)
        scored.append((total_score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


class VectorStore:
    """Hybrid vector and full-text search store with Reciprocal Rank Fusion."""

    @staticmethod
    def save_chunks(
        session_id: str, chunks: List[Dict[str, Any]], embeddings: List[np.ndarray], document_id: Optional[str] = None
    ):
        """Persist chunks and embeddings."""
        database.save_chunks(session_id, chunks, embeddings, document_id=document_id)

    @classmethod
    def search(
        cls,
        session_id: Optional[str],
        query: str,
        top_k: Optional[int] = None,
        active_files: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Perform hybrid retrieval using Reciprocal Rank Fusion (RRF).
        If session_id is None, searches across all documents in the library.
        """
        settings = get_settings()
        k = top_k or settings.TOP_K
        q_norm = " ".join(query.strip().lower().split())
        files_key = tuple(sorted(active_files)) if active_files else None
        cache_key = (database.get_chunk_cache_version(), session_id, files_key, q_norm, k)
        cached = _SEARCH_CACHE.get(cache_key)
        if cached is not None:
            return [dict(item) for item in cached]

        if settings.is_postgres and HAS_PGVECTOR:
            try:
                results = cls._search_postgres_hybrid(session_id, query, k, active_files)
            except Exception as e:
                logger.warning(f"PostgreSQL pgvector search failed, falling back to local hybrid search: {e}")
                results = cls._search_local_hybrid(session_id, query, k, active_files)
        else:
            results = cls._search_local_hybrid(session_id, query, k, active_files)

        results = _rerank_candidates(query, results, k)

        if len(_SEARCH_CACHE) >= _MAX_SEARCH_CACHE:
            _SEARCH_CACHE.pop(next(iter(_SEARCH_CACHE)))
        _SEARCH_CACHE[cache_key] = [dict(item) for item in results]
        return results

    @classmethod
    def search_stratified(
        cls,
        session_id: str,
        query: str,
        top_k: int = 10,
        active_files: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve broad multi-page and multi-document coverage for overview/summary/risk queries."""
        hybrid = cls.search(session_id=session_id, query=query, top_k=top_k, active_files=active_files)
        chunks, _ = database.get_chunks_and_embeddings(session_id=session_id, active_files=active_files)
        if not chunks:
            return hybrid

        seen_ids = {str(c.get("id")) for c in hybrid if c.get("id") is not None}
        by_doc: Dict[str, List[Dict[str, Any]]] = {}
        for c in chunks:
            fname = c.get("source_file") or c.get("filename") or "Document"
            by_doc.setdefault(fname, []).append(c)

        extra: List[Dict[str, Any]] = []
        # Pick evenly spaced chunks across pages for each document to ensure full-document coverage
        for fname, doc_chunks in by_doc.items():
            doc_chunks_sorted = sorted(
                doc_chunks, key=lambda x: (x.get("page") or x.get("page_number") or 1, str(x.get("id") or ""))
            )
            step = max(1, len(doc_chunks_sorted) // 4)
            for c in doc_chunks_sorted[::step][:4]:
                cid = str(c.get("id"))
                if cid not in seen_ids:
                    seen_ids.add(cid)
                    item = dict(c)
                    item.setdefault("relevance_score", 0.5)
                    extra.append(item)

        combined = hybrid[:6] + extra
        return combined[:top_k]

    @classmethod
    def _search_postgres_hybrid(
        cls, session_id: Optional[str], query: str, top_k: int, active_files: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Execute PostgreSQL pgvector cosine similarity + GIN tsvector full-text search,
        fused with Reciprocal Rank Fusion (RRF).
        """
        q_emb = get_query_embedding(query)
        q_emb_list = q_emb.tolist()

        where_clauses: List[str] = []
        candidate_limit = max(top_k * 4, 24)
        params: Dict[str, Any] = {
            "q_emb": str(q_emb_list),
            "query": query,
            "limit": candidate_limit,
        }
        if session_id:
            where_clauses.append("session_id = :session_id")
            params["session_id"] = session_id
        if active_files:
            where_clauses.append("filename = ANY(:active_files)")
            params["active_files"] = list(active_files)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        sparse_where_sql = ("WHERE " + " AND ".join(where_clauses) + " AND ") if where_clauses else "WHERE "

        with get_db() as db:
            # 1. Dense search using pgvector cosine distance operator <=>
            dense_sql = text(f"""
                SELECT id, document_id, session_id, filename, page_number, content, chunk_type, section_path, metadata,
                       1 - (embedding <=> CAST(:q_emb AS vector)) as similarity
                FROM chunks
                {where_sql}
                ORDER BY embedding <=> CAST(:q_emb AS vector) ASC
                LIMIT :limit
            """)
            dense_rows = db.execute(dense_sql, params).fetchall()

            # 2. Sparse full-text search using ts_rank over section_path + content
            sparse_sql = text(f"""
                SELECT id, document_id, session_id, filename, page_number, content, chunk_type, section_path, metadata,
                       ts_rank_cd(to_tsvector('english', coalesce(section_path, '') || ' ' || content), plainto_tsquery('english', :query)) as rank_score
                FROM chunks
                {sparse_where_sql} to_tsvector('english', coalesce(section_path, '') || ' ' || content) @@ plainto_tsquery('english', :query)
                ORDER BY rank_score DESC
                LIMIT :limit
            """)
            sparse_rows = db.execute(sparse_sql, params).fetchall()

            dense_ids = [r.id for r in dense_rows]
            sparse_ids = [r.id for r in sparse_rows]

            # Reciprocal Rank Fusion
            rrf_scores = compute_rrf(dense_ids, sparse_ids, k=60)

            chunk_map = {}
            sim_map = {}
            for r in dense_rows:
                chunk_map[r.id] = r
                sim_map[r.id] = float(r.similarity)
            for r in sparse_rows:
                if r.id not in chunk_map:
                    chunk_map[r.id] = r

            sorted_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)[:candidate_limit]

            results = []
            for cid in sorted_ids:
                row = chunk_map[cid]
                meta = row.metadata or {}
                results.append(
                    {
                        "id": row.id,
                        "document_id": getattr(row, "document_id", None),
                        "session_id": getattr(row, "session_id", None),
                        "source_file": row.filename,
                        "filename": row.filename,
                        "page": row.page_number,
                        "page_number": row.page_number,
                        "text": row.content,
                        "content": row.content,
                        "chunk_type": row.chunk_type,
                        "section_path": getattr(row, "section_path", None) or meta.get("section_path"),
                        "relevance_score": sim_map.get(cid, round(rrf_scores[cid] * 10, 4)),
                        "rrf_score": rrf_scores[cid],
                        "metadata": meta,
                    }
                )

            logger.info(f"[VectorStore PG Hybrid] Query: '{query}' | retrieved={len(results)}")
            return results

    @classmethod
    def _search_local_hybrid(
        cls, session_id: Optional[str], query: str, top_k: int, active_files: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Local/SQLite fallback:
        Computes dense Fastembed cosine similarity + token keyword overlap, fused with RRF.
        """
        chunks, embeddings = database.get_chunks_and_embeddings(session_id=session_id, active_files=active_files)
        if len(chunks) == 0 or embeddings.shape[0] == 0:
            return []

        q_emb = get_query_embedding(query)

        # 1. Dense cosine similarity ranking
        dense_scores = np.dot(embeddings, q_emb)
        dense_order = np.argsort(dense_scores)[::-1]
        dense_ranked_ids = [str(chunks[i]["id"]) for i in dense_order]

        # 2. Sparse keyword matching ranking (include section_path & clean punctuation)
        q_tokens = _tokenize_alnum(query) - _RERANK_STOPWORDS
        if not q_tokens:
            q_tokens = _tokenize_alnum(query)
        sparse_scores = []
        for c in chunks:
            sec = c.get("section_path") or (c.get("metadata") or {}).get("section_path") or ""
            text_tokens = _tokenize_alnum(f"{sec} {c.get('text', '')}")
            overlap = len(q_tokens & text_tokens)
            sparse_scores.append(overlap)

        sparse_order = np.argsort(np.array(sparse_scores))[::-1]
        sparse_ranked_ids = [str(chunks[i]["id"]) for i in sparse_order if sparse_scores[i] > 0]

        # 3. Reciprocal Rank Fusion
        rrf_scores = compute_rrf(dense_ranked_ids, sparse_ranked_ids, k=60)

        candidate_limit = max(top_k * 4, 24)
        chunk_lookup = {str(c["id"]): (c, dense_scores[i]) for i, c in enumerate(chunks)}
        sorted_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)[:candidate_limit]

        results = []
        for cid in sorted_ids:
            chunk, d_score = chunk_lookup[cid]
            item = dict(chunk)
            item["relevance_score"] = float(d_score)
            item["rrf_score"] = rrf_scores[cid]
            results.append(item)

        logger.info(f"[VectorStore Local Hybrid] Query: '{query}' | top_k={top_k} | retrieved={len(results)}")
        return results
