"""
Query and streaming QA endpoints for Veridocs.
Retrieves top document chunks, streams token-by-token answers from OpenAI/Groq/Ollama,
rewrites follow-up questions, detects small talk, emits real citations, and performs citation check.
"""

import asyncio
import re
import logging
from typing import List, Dict, Any, Optional, Tuple
from fastapi import APIRouter, HTTPException, Request

from models.schemas import (
    QueryRequest,
    StreamQueryRequest,
    QueryResponse,
    SourceInfo,
    CitationInfo,
    CitationCheckResult,
)
from services.vector_store import VectorStore
from services.llm_service import get_llm_service, LLMService
from services.verification import extract_citations_from_answer, check_citations
from services.pdf_processor import validate_question
from core.rate_limiter import check_rate_limit, get_client_ip
from core.sse import format_sse, sse_response
from core import database

logger = logging.getLogger(__name__)
router = APIRouter(tags=["query"])

SMALL_TALK_RESPONSES = {
    "hi": "Hello! How can I help you analyze your document today?",
    "hello": "Hello! How can I help you analyze your document today?",
    "hey": "Hey there! Ask me any question about your uploaded document.",
    "ok thanks": "You're welcome! Let me know if you need anything else from the document.",
    "ok thank you": "You're welcome! Let me know if you need anything else from the document.",
    "thanks": "You're welcome! Happy to help.",
    "thank you": "You're welcome! Happy to help.",
    "cool thanks": "Glad to help! Let me know if you have more questions.",
    "great thanks": "You're welcome! Let me know if you need any more details.",
    "bye": "Goodbye! Feel free to return whenever you need document verification.",
    "goodbye": "Goodbye! Have a great day.",
}


def detect_small_talk(question: str) -> Optional[str]:
    """Check if question is conversational small talk that doesn't need document retrieval."""
    clean = re.sub(r"[^\w\s]", "", question.strip().lower())
    clean = " ".join(clean.split())
    if clean in SMALL_TALK_RESPONSES:
        return SMALL_TALK_RESPONSES[clean]
    if re.match(r"^(?:ok\s+)?(?:thanks|thank\s+you|thx)(?:\s+(?:very\s+much|a\s+lot|so\s+much))?$", clean):
        return "You're welcome! Let me know if you need anything else from the document."
    if re.match(r"^(?:hi|hello|hey|greetings)(?:\s+there)?$", clean):
        return "Hello! How can I help you analyze your document today?"
    return None


def rewrite_query_for_retrieval(question: str, history: Optional[List[Dict[str, str]]], llm: LLMService) -> str:
    """Rewrite follow-up questions referencing previous turns into a standalone retrieval query."""
    if not history or len(history) == 0:
        return question

    PRONOUN_OR_FOLLOWUP_RE = re.compile(
        r"\b(it|its|they|their|them|he|him|his|she|her|this|that|these|those|first\s+one|second\s+one|last\s+one|second\s+role|first\s+role|previous\s+role|other\s+role|former|latter)\b|^(what\s+about|how\s+about|what\s+if|and\s+what|tell\s+me\s+more|elaborate|explain\s+more|why\?|when\?|where\?|which\s+one\?)\b",
        re.IGNORECASE,
    )

    clean_q = question.strip()
    if not PRONOUN_OR_FOLLOWUP_RE.search(clean_q) and len(clean_q.split()) >= 6:
        return question

    if not llm.is_configured() or not llm.client:
        return question

    if llm.client is None:
        return question

    try:
        messages = _build_rewrite_messages(clean_q, history)
        extra_body = _rewrite_extra_body(llm)

        res = llm.client.chat.completions.create(
            model=llm.model,
            messages=messages,
            temperature=0.0,
            max_tokens=80,
            extra_body=extra_body if extra_body else None,
        )
        return _parse_rewritten_query(question, res.choices[0].message.content)
    except Exception as e:
        logger.warning(f"Query rewrite fallback to original: {e}")

    return question


def _should_rewrite_query(question: str, history: Optional[List[Dict[str, str]]], llm: LLMService) -> Optional[str]:
    if not history or len(history) == 0:
        return None
    pronoun_re = re.compile(
        r"\b(it|its|they|their|them|he|him|his|she|her|this|that|these|those|first\s+one|second\s+one|last\s+one|second\s+role|first\s+role|previous\s+role|other\s+role|former|latter)\b|^(what\s+about|how\s+about|what\s+if|and\s+what|tell\s+me\s+more|elaborate|explain\s+more|why\?|when\?|where\?|which\s+one\?)\b",
        re.IGNORECASE,
    )
    clean_q = question.strip()
    if not pronoun_re.search(clean_q) and len(clean_q.split()) >= 6:
        return None
    if not llm.is_configured():
        return None
    return clean_q


def _build_rewrite_messages(clean_q: str, history: Optional[List[Dict[str, str]]]) -> List[Any]:
    messages: List[Any] = [
        {
            "role": "system",
            "content": (
                "You are a search query rewriter for document retrieval. "
                "Given the conversation history, rewrite the user's latest follow-up question "
                "into a single self-contained document search query that preserves specific entity names and keywords. "
                "Do NOT answer the question. Output ONLY the rewritten search query in 1 short line with no extra text."
            ),
        }
    ]
    for h in (history or [])[-4:]:
        role = h.get("role", "user")
        if role in ("user", "assistant"):
            messages.append({"role": role, "content": h.get("content", "")})
    messages.append({"role": "user", "content": clean_q})
    return messages


def _rewrite_extra_body(llm: LLMService) -> Dict[str, Any]:
    extra_body: Dict[str, Any] = {}
    if "groq.com" in llm.base_url and "gpt-oss" in llm.model:
        extra_body["reasoning_format"] = "hidden"
        extra_body["reasoning_effort"] = "low"
    return extra_body


def _parse_rewritten_query(original_question: str, content: Optional[str]) -> str:
    rewritten = (content or "").strip()
    rewritten = re.sub(r"^(Rewritten\s*Query|Standalone\s*Query|Query):\s*", "", rewritten, flags=re.IGNORECASE).strip(
        '"\n '
    )
    if rewritten and len(rewritten) > 3:
        logger.info(f"[Query Rewrite] Original: '{original_question}' -> Standalone: '{rewritten}'")
        return rewritten
    return original_question


async def rewrite_query_for_retrieval_async(
    question: str, history: Optional[List[Dict[str, str]]], llm: LLMService
) -> str:
    """Async version of query rewriting using native AsyncOpenAI client when available."""
    clean_q = _should_rewrite_query(question, history, llm)
    if clean_q is None:
        return question

    if llm.async_client is not None:
        try:
            messages = _build_rewrite_messages(clean_q, history)
            extra_body = _rewrite_extra_body(llm)
            res = await asyncio.wait_for(
                llm.async_client.chat.completions.create(
                    model=llm.model,
                    messages=messages,
                    temperature=0.0,
                    max_tokens=80,
                    extra_body=extra_body if extra_body else None,
                ),
                timeout=10.0,
            )
            return _parse_rewritten_query(question, res.choices[0].message.content)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"Async query rewrite fallback to original: {e}")
            return question

    if llm.client is not None:
        return await asyncio.to_thread(rewrite_query_for_retrieval, question, history, llm)
    return question


_BROAD_QUERY_RE = re.compile(
    r"\b(summarize|summary|overview|key\s+points|main\s+points|key\s+takeaways|main\s+risks|risks|liabilities|highlights|what\s+is\s+(?:this|the)\s+(?:document|agreement|report|resume)\s+about)\b",
    re.IGNORECASE,
)


def is_broad_question(question: str) -> bool:
    """Return True for high-level overview/summary/risk questions that need whole-document coverage."""
    return bool(_BROAD_QUERY_RE.search(question or ""))


def _load_cached_summary_report_chunks(session_id: str, active_files: Optional[List[str]]) -> List[Dict[str, Any]]:
    """Load cached DocumentSummary / DocumentReport records for the session as high-level context chunks."""
    chunks: List[Dict[str, Any]] = []
    try:
        from models.orm import Document, DocumentSummary, DocumentReport

        with database.get_db() as db:
            q = db.query(Document).filter(Document.session_id == session_id)
            if active_files:
                q = q.filter(Document.filename.in_(list(active_files)))
            docs = q.all()
            doc_map = {d.id: d.filename for d in docs}
            if not doc_map:
                return []

            summaries = (
                db.query(DocumentSummary)
                .filter(DocumentSummary.document_id.in_(list(doc_map.keys())), DocumentSummary.status == "ready")
                .all()
            )
            for s in summaries:
                fname = doc_map.get(s.document_id, "Document")
                s_data = s.summary_json or {}
                parts = []
                if s_data.get("main_purpose"):
                    parts.append(f"Main Purpose: {s_data['main_purpose']}")
                if s_data.get("important_points"):
                    pts = "; ".join(
                        str(p.get("text", p) if isinstance(p, dict) else p) for p in s_data["important_points"][:5]
                    )
                    if pts:
                        parts.append(f"Important Points: {pts}")
                if s_data.get("conclusion"):
                    parts.append(f"Conclusion: {s_data['conclusion']}")
                if parts:
                    chunks.append(
                        {
                            "id": f"summary-{s.document_id}",
                            "document_id": s.document_id,
                            "source_file": fname,
                            "filename": fname,
                            "page": 1,
                            "page_number": 1,
                            "section_path": "Document Summary",
                            "text": "\n".join(parts),
                            "content": "\n".join(parts),
                            "chunk_type": "text",
                            "extraction_method": "text_layer",
                            "relevance_score": 0.95,
                        }
                    )

            reports = db.query(DocumentReport).filter(DocumentReport.document_id.in_(list(doc_map.keys()))).all()
            for r in reports:
                fname = doc_map.get(r.document_id, "Document")
                r_data = r.report_json or {}
                parts = []
                if r_data.get("executive_summary"):
                    parts.append(f"Executive Summary: {r_data['executive_summary']}")
                if r_data.get("risks"):
                    r_txt = "; ".join(str(x.get("text", x) if isinstance(x, dict) else x) for x in r_data["risks"][:5])
                    if r_txt:
                        parts.append(f"Key Risks: {r_txt}")
                if r_data.get("important_findings"):
                    f_txt = "; ".join(
                        str(x.get("text", x) if isinstance(x, dict) else x) for x in r_data["important_findings"][:5]
                    )
                    if f_txt:
                        parts.append(f"Findings: {f_txt}")
                if parts:
                    chunks.append(
                        {
                            "id": f"report-{r.document_id}",
                            "document_id": r.document_id,
                            "source_file": fname,
                            "filename": fname,
                            "page": 1,
                            "page_number": 1,
                            "section_path": "Risk & Findings Report",
                            "text": "\n".join(parts),
                            "content": "\n".join(parts),
                            "chunk_type": "text",
                            "extraction_method": "text_layer",
                            "relevance_score": 0.95,
                        }
                    )
    except Exception as e:
        logger.debug(f"Summary/report lookup skipped: {e}")
    return chunks


def _build_followup_suggestions(question: str, answer: str, chunks: List[Dict[str, Any]]) -> List[str]:
    """Generate 2-3 concise contextual follow-up questions based on cited sections and answer."""
    if (
        not answer
        or "couldn't find this in the document" in answer.lower()
        or "not found in the document" in answer.lower()
    ):
        return []
    suggestions: List[str] = []
    seen: set[str] = set()
    q_lower = question.lower()
    for c in chunks:
        sec = (c.get("section_path") or (c.get("metadata") or {}).get("section_path") or "").strip()
        if not sec or sec in ("Document Summary", "Risk & Findings Report"):
            continue
        sec_clean = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", sec).strip(" :")
        if not sec_clean or len(sec_clean) > 55:
            continue
        if sec_clean.lower() in q_lower:
            continue
        cand = f"What are the key details in {sec_clean}?"
        if cand.lower() not in seen:
            seen.add(cand.lower())
            suggestions.append(cand)
        if len(suggestions) >= 3:
            break
    if not suggestions:
        suggestions = [
            "Can you elaborate on the key risks or obligations?",
            "What are the main dates or deadlines mentioned?",
        ]
    return suggestions[:3]


def _extract_llm_headers(request: Request) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    x_api_key = request.headers.get("X-LLM-API-Key") or request.headers.get("X-OpenAI-Key")
    x_base_url = request.headers.get("X-LLM-Base-Url")
    x_model = request.headers.get("X-LLM-Model")
    return x_api_key, x_base_url, x_model


def _is_system_notice_answer(answer: str, llm: LLMService) -> bool:
    lower_ans = answer.lower()
    return (
        not llm.is_configured()
        or answer.strip().startswith("⚠️")
        or "No LLM is configured" in answer
        or "Rate Limit Reached" in answer
        or "not found in the document" in lower_ans
        or "couldn't find this in the document" in lower_ans
    )


def _safe_log_query(
    session_id: str,
    question: str,
    retrieval_strategy: str,
    check_result: Optional[Dict[str, Any]],
) -> None:
    try:
        database.log_query(
            session_id=session_id,
            question=question,
            retrieval_strategy=retrieval_strategy,
            citation_score=check_result.get("citation_score") if check_result else None,
            total_claims=check_result.get("total_claims", 0) if check_result else 0,
            supported_claims=check_result.get("supported_claims", 0) if check_result else 0,
        )
    except Exception as e:
        logger.debug(f"Query log skipped: {e}")


async def _retrieve_chunks_for_query(
    question: str,
    search_query: str,
    session_id: str,
    active_files: Optional[List[str]],
) -> Tuple[List[Dict[str, Any]], str, int, int]:
    """Run graph routing + stratified/hybrid vector search without blocking the event loop."""
    retrieval_strategy = "hybrid"
    graph_chunks: List[Dict[str, Any]] = []
    try:

        def _run_graph_route():
            with database.get_db() as db:
                from services.graph.router import GraphQARouter

                router_svc = GraphQARouter(db)
                return router_svc.route_query(question, session_id=session_id, active_files=active_files)

        graph_chunks, strat = await asyncio.to_thread(_run_graph_route)
        if graph_chunks:
            retrieval_strategy = strat
    except Exception as eg:
        logger.debug(f"Graph QA routing bypassed: {eg}")

    broad = is_broad_question(search_query) or is_broad_question(question)
    if broad:
        summary_chunks = await asyncio.to_thread(_load_cached_summary_report_chunks, session_id, active_files)
        vector_chunks = await asyncio.to_thread(
            VectorStore.search_stratified,
            session_id=session_id,
            query=search_query,
            top_k=10,
            active_files=active_files,
        )
        if summary_chunks:
            vector_chunks = summary_chunks[:3] + vector_chunks[:8]
            retrieval_strategy = "summary_stratified"
        else:
            retrieval_strategy = "stratified"
    else:
        vector_chunks = await asyncio.to_thread(
            VectorStore.search,
            session_id=session_id,
            query=search_query,
            active_files=active_files,
        )

    chunks = (graph_chunks[:4] + vector_chunks[:4]) if graph_chunks else vector_chunks
    return chunks, retrieval_strategy, len(graph_chunks), len(vector_chunks)


@router.post("/api/query", response_model=QueryResponse)
async def query_documents(request: Request, body: QueryRequest):
    """Answer a question based on uploaded documents using vector search and LLM."""
    validate_question(body.question)
    session = database.get_session(body.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found. Please upload documents first.")

    # 1. Check for conversational small talk: bypass retrieval and citation check
    small_talk_reply = detect_small_talk(body.question)
    if small_talk_reply:
        return QueryResponse(
            answer=small_talk_reply,
            sources=[],
            citations=[],
            citation_check=None,
        )

    # Abuse protection: Rate limit per IP unless custom key is provided
    client_ip = get_client_ip(request)
    x_api_key, x_base_url, x_model = _extract_llm_headers(request)

    limit_err = check_rate_limit(client_ip, action="query", has_custom_key=bool(x_api_key))
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    llm = get_llm_service(base_url=x_base_url, api_key=x_api_key, model=x_model)

    # 2. Rewrite follow-ups into standalone retrieval query if needed
    search_query = await rewrite_query_for_retrieval_async(body.question, body.history, llm)

    # 3. Graph-Aware + Vector Retrieval
    chunks, retrieval_strategy, n_graph, n_vec = await _retrieve_chunks_for_query(
        body.question, search_query, body.session_id, body.active_files
    )

    logger.info(
        f"[Retrieval Decision] Strategy: {retrieval_strategy} | Graph Chunks: {n_graph} | Vector Chunks: {n_vec}"
    )

    if not chunks:
        return QueryResponse(
            answer="I couldn't find this in the document.",
            sources=[],
            citations=[],
            citation_check=None,
            retrieval_strategy=retrieval_strategy,
        )

    # 4. Generate answer
    try:
        answer = await asyncio.to_thread(llm.generate_answer, body.question, chunks, history=body.history)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"LLM query failed: {e}")
        raise HTTPException(
            status_code=500,
            detail="LLM request failed. Please verify your API key, endpoint configuration, and provider availability.",
        ) from e

    # 5. Extract citations and check grounding
    is_system_notice = _is_system_notice_answer(answer, llm)
    citations = extract_citations_from_answer(answer, chunks) if not is_system_notice else []
    check_result = await asyncio.to_thread(check_citations, answer, chunks) if not is_system_notice else None

    if not is_system_notice:
        _safe_log_query(body.session_id, body.question, retrieval_strategy, check_result)

    sources = [
        SourceInfo(
            page=c.get("page") or c.get("page_number", 1),
            snippet=(c.get("text") or c.get("content", ""))[:300],
            source_file=c.get("source_file") or c.get("filename", "Document"),
            relevance_score=c.get("relevance_score"),
            chunk_type=c.get("chunk_type", "text"),
            extraction_method=c.get("extraction_method", "text_layer"),
            section_path=c.get("section_path") or (c.get("metadata") or {}).get("section_path"),
        )
        for c in chunks
    ]

    return QueryResponse(
        answer=answer,
        sources=sources,
        citations=[CitationInfo(**c) for c in citations],
        citation_check=CitationCheckResult(**check_result) if check_result else None,
        retrieval_strategy=retrieval_strategy,
    )


@router.post("/api/query/stream")
async def stream_query_endpoint(request: Request, body: StreamQueryRequest):
    """Stream answer tokens via Server-Sent Events with citations and citation check."""
    validate_question(body.question)
    session = database.get_session(body.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found. Please upload documents first.")

    # Abuse protection: Rate limit per IP unless custom key is provided
    client_ip = get_client_ip(request)
    x_api_key, x_base_url, x_model = _extract_llm_headers(request)

    limit_err = check_rate_limit(client_ip, action="query", has_custom_key=bool(x_api_key))
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    async def event_generator():
        # 1. Handle small talk directly: skip retrieval and citation check
        small_talk_reply = detect_small_talk(body.question)
        if small_talk_reply:
            yield format_sse({"text": small_talk_reply}, event="token")
            yield format_sse({}, event="done")
            return

        try:
            llm = get_llm_service(base_url=x_base_url, api_key=x_api_key, model=x_model)

            # 2. Rewrite follow-ups into standalone query for retrieval
            search_query = await rewrite_query_for_retrieval_async(body.question, body.history, llm)

            # 3. Graph-Aware + Vector Retrieval
            chunks, retrieval_strategy, n_graph, n_vec = await _retrieve_chunks_for_query(
                body.question, search_query, body.session_id, body.active_files
            )

            logger.info(f"[Stream Retrieval] Strategy: {retrieval_strategy} | Graph: {n_graph} | Vector: {n_vec}")

            if not chunks:
                yield format_sse({"text": "I couldn't find this in the document."}, event="token")
                yield format_sse({}, event="done")
                return

            yield format_sse({"strategy": retrieval_strategy}, event="strategy")

            # 4. Stream LLM tokens
            full_answer = ""
            async for token in llm.generate_answer_stream(body.question, chunks, history=body.history):
                full_answer += token
                yield format_sse({"text": token}, event="token")

            # 5. Extract citations and check grounding ONLY on real answers
            is_system_notice = _is_system_notice_answer(full_answer, llm)

            if full_answer and not is_system_notice:
                citations = extract_citations_from_answer(full_answer, chunks)
                for c in citations:
                    yield format_sse(c, event="citation")

                check_result = await asyncio.to_thread(check_citations, full_answer, chunks)
                if check_result.get("total_claims", 0) > 0:
                    yield format_sse(check_result, event="citation_check")

                followups = _build_followup_suggestions(body.question, full_answer, chunks)
                if followups:
                    yield format_sse({"suggestions": followups}, event="followups")

                _safe_log_query(body.session_id, body.question, retrieval_strategy, check_result)

            yield format_sse({}, event="done")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error during query stream: {e}", exc_info=True)
            yield format_sse({"message": "An internal error occurred while streaming the response."}, event="error")
            yield format_sse({}, event="done")

    return sse_response(event_generator())
