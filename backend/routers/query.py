"""
Query and streaming QA endpoints for Veridocs.
Retrieves top document chunks, streams token-by-token answers from OpenAI/Groq/Ollama,
rewrites follow-up questions, detects small talk, emits real citations, and performs citation check.
"""

import asyncio
import re
import json
import logging
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from models import QueryRequest, StreamQueryRequest, QueryResponse, SourceInfo, CitationInfo, CitationCheckResult
from vector_store import VectorStore
from llm_service import get_llm_service, LLMService
from verification import extract_citations_from_answer, check_citations
from pdf_processor import validate_question
from rate_limiter import check_rate_limit
import database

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

    try:
        messages = [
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
        for h in history[-4:]:
            role = h.get("role", "user")
            if role in ("user", "assistant"):
                messages.append({"role": role, "content": h.get("content", "")})
        messages.append({"role": "user", "content": clean_q})

        extra_body = {}
        if "groq.com" in llm.base_url and "gpt-oss" in llm.model:
            extra_body["reasoning_format"] = "hidden"
            extra_body["reasoning_effort"] = "low"

        res = llm.client.chat.completions.create(
            model=llm.model,
            messages=messages,
            temperature=0.0,
            max_tokens=80,
            extra_body=extra_body if extra_body else None,
        )
        rewritten = res.choices[0].message.content.strip()
        rewritten = re.sub(
            r"^(Rewritten\s*Query|Standalone\s*Query|Query):\s*", "", rewritten, flags=re.IGNORECASE
        ).strip('"\n ')
        if rewritten and len(rewritten) > 3:
            logger.info(f"[Query Rewrite] Original: '{question}' -> Standalone: '{rewritten}'")
            return rewritten
    except Exception as e:
        logger.warning(f"Query rewrite fallback to original: {e}")

    return question


def _sse_event(event_type: str, data: Dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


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
        from models_db import Document, DocumentSummary, DocumentReport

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
                parts = []
                if s.main_purpose:
                    parts.append(f"Main Purpose: {s.main_purpose}")
                if s.important_points:
                    pts = "; ".join(str(p.get("text", p) if isinstance(p, dict) else p) for p in s.important_points[:5])
                    if pts:
                        parts.append(f"Important Points: {pts}")
                if s.conclusion:
                    parts.append(f"Conclusion: {s.conclusion}")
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
                parts = []
                if r.executive_summary:
                    parts.append(f"Executive Summary: {r.executive_summary}")
                if r.risks:
                    r_txt = "; ".join(str(x.get("text", x) if isinstance(x, dict) else x) for x in r.risks[:5])
                    if r_txt:
                        parts.append(f"Key Risks: {r_txt}")
                if r.important_findings:
                    f_txt = "; ".join(
                        str(x.get("text", x) if isinstance(x, dict) else x) for x in r.important_findings[:5]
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
    client_ip = request.client.host if request.client else "127.0.0.1"
    x_api_key = request.headers.get("X-LLM-API-Key") or request.headers.get("X-OpenAI-Key")
    x_base_url = request.headers.get("X-LLM-Base-Url")
    x_model = request.headers.get("X-LLM-Model")

    limit_err = check_rate_limit(client_ip, action="query", has_custom_key=bool(x_api_key))
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    llm = get_llm_service(base_url=x_base_url, api_key=x_api_key, model=x_model)

    # 2. Rewrite follow-ups into standalone retrieval query if needed
    search_query = await asyncio.to_thread(rewrite_query_for_retrieval, body.question, body.history, llm)

    # 3. Graph-Aware Query Routing
    retrieval_strategy = "hybrid"
    graph_chunks = []
    try:

        def _run_graph_route():
            with database.get_db() as db:
                from graph.router import GraphQARouter

                router_svc = GraphQARouter(db)
                return router_svc.route_query(body.question, session_id=body.session_id, active_files=body.active_files)

        graph_chunks, strat = await asyncio.to_thread(_run_graph_route)
        if graph_chunks:
            retrieval_strategy = strat
    except Exception as eg:
        logger.debug(f"Graph QA routing bypassed: {eg}")

    # Retrieve vector chunks without blocking the event loop
    broad = is_broad_question(search_query) or is_broad_question(body.question)
    if broad:
        summary_chunks = await asyncio.to_thread(_load_cached_summary_report_chunks, body.session_id, body.active_files)
        vector_chunks = await asyncio.to_thread(
            VectorStore.search_stratified,
            session_id=body.session_id,
            query=search_query,
            top_k=10,
            active_files=body.active_files,
        )
        if summary_chunks:
            vector_chunks = summary_chunks[:3] + vector_chunks[:8]
            retrieval_strategy = "summary_stratified"
        else:
            retrieval_strategy = "stratified"
    else:
        vector_chunks = await asyncio.to_thread(
            VectorStore.search,
            session_id=body.session_id,
            query=search_query,
            active_files=body.active_files,
        )

    if graph_chunks:
        chunks = graph_chunks[:4] + vector_chunks[:4]
    else:
        chunks = vector_chunks

    logger.info(
        f"[Retrieval Decision] Strategy: {retrieval_strategy} | Graph Chunks: {len(graph_chunks)} | Vector Chunks: {len(vector_chunks)}"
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
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"LLM query failed: {e}")
        raise HTTPException(status_code=500, detail=f"LLM request error: {str(e)}")

    # 5. Extract citations and check grounding
    lower_ans = answer.lower()
    is_system_notice = (
        not llm.is_configured()
        or answer.strip().startswith("⚠️")
        or "No LLM is configured" in answer
        or "not found in the document" in lower_ans
        or "couldn't find this in the document" in lower_ans
    )
    citations = extract_citations_from_answer(answer, chunks) if not is_system_notice else []
    check_result = await asyncio.to_thread(check_citations, answer, chunks) if not is_system_notice else None

    if not is_system_notice:
        try:
            database.log_query(
                session_id=body.session_id,
                question=body.question,
                retrieval_strategy=retrieval_strategy,
                citation_score=check_result.get("citation_score") if check_result else None,
                total_claims=check_result.get("total_claims", 0) if check_result else 0,
                supported_claims=check_result.get("supported_claims", 0) if check_result else 0,
            )
        except Exception as e:
            logger.debug(f"Query log skipped: {e}")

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
    client_ip = request.client.host if request.client else "127.0.0.1"
    x_api_key = request.headers.get("X-LLM-API-Key") or request.headers.get("X-OpenAI-Key")
    x_base_url = request.headers.get("X-LLM-Base-Url")
    x_model = request.headers.get("X-LLM-Model")

    limit_err = check_rate_limit(client_ip, action="query", has_custom_key=bool(x_api_key))
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    async def event_generator():

        # 1. Handle small talk directly: skip retrieval and citation check
        small_talk_reply = detect_small_talk(body.question)
        if small_talk_reply:
            yield _sse_event("token", {"text": small_talk_reply})
            yield _sse_event("done", {})
            return

        try:
            llm = get_llm_service(base_url=x_base_url, api_key=x_api_key, model=x_model)

            # 2. Rewrite follow-ups into standalone query for retrieval
            search_query = await asyncio.to_thread(rewrite_query_for_retrieval, body.question, body.history, llm)

            # 3. Graph-Aware Query Routing
            retrieval_strategy = "hybrid"
            graph_chunks = []
            try:

                def _run_stream_graph_route():
                    with database.get_db() as db:
                        from graph.router import GraphQARouter

                        router_svc = GraphQARouter(db)
                        return router_svc.route_query(
                            body.question, session_id=body.session_id, active_files=body.active_files
                        )

                graph_chunks, strat = await asyncio.to_thread(_run_stream_graph_route)
                if graph_chunks:
                    retrieval_strategy = strat
            except Exception as eg:
                logger.debug(f"Graph QA routing bypassed in stream: {eg}")

            # Retrieve top vector chunks without blocking the event loop
            broad = is_broad_question(search_query) or is_broad_question(body.question)
            if broad:
                summary_chunks = await asyncio.to_thread(
                    _load_cached_summary_report_chunks, body.session_id, body.active_files
                )
                vector_chunks = await asyncio.to_thread(
                    VectorStore.search_stratified,
                    session_id=body.session_id,
                    query=search_query,
                    top_k=10,
                    active_files=body.active_files,
                )
                if summary_chunks:
                    vector_chunks = summary_chunks[:3] + vector_chunks[:8]
                    retrieval_strategy = "summary_stratified"
                else:
                    retrieval_strategy = "stratified"
            else:
                vector_chunks = await asyncio.to_thread(
                    VectorStore.search,
                    session_id=body.session_id,
                    query=search_query,
                    active_files=body.active_files,
                )

            if graph_chunks:
                chunks = graph_chunks[:4] + vector_chunks[:4]
            else:
                chunks = vector_chunks

            logger.info(
                f"[Stream Retrieval] Strategy: {retrieval_strategy} | Graph: {len(graph_chunks)} | Vector: {len(vector_chunks)}"
            )

            if not chunks:
                yield _sse_event("token", {"text": "I couldn't find this in the document."})
                yield _sse_event("done", {})
                return

            yield _sse_event("strategy", {"strategy": retrieval_strategy})

            # 4. Stream LLM tokens
            full_answer = ""
            async for token in llm.generate_answer_stream(body.question, chunks, history=body.history):
                full_answer += token
                yield _sse_event("token", {"text": token})

            # 5. Extract citations and check grounding ONLY on real answers
            lower_full = full_answer.lower()
            is_system_notice = (
                not llm.is_configured()
                or full_answer.strip().startswith("⚠️")
                or "No LLM is configured" in full_answer
                or "Rate Limit Reached" in full_answer
                or "not found in the document" in lower_full
                or "couldn't find this in the document" in lower_full
            )

            if full_answer and not is_system_notice:
                citations = extract_citations_from_answer(full_answer, chunks)
                for c in citations:
                    yield _sse_event("citation", c)

                check_result = await asyncio.to_thread(check_citations, full_answer, chunks)
                if check_result.get("total_claims", 0) > 0:
                    yield _sse_event("citation_check", check_result)

                followups = _build_followup_suggestions(body.question, full_answer, chunks)
                if followups:
                    yield _sse_event("followups", {"suggestions": followups})

                try:
                    database.log_query(
                        session_id=body.session_id,
                        question=body.question,
                        retrieval_strategy=retrieval_strategy,
                        citation_score=check_result.get("citation_score") if check_result else None,
                        total_claims=check_result.get("total_claims", 0) if check_result else 0,
                        supported_claims=check_result.get("supported_claims", 0) if check_result else 0,
                    )
                except Exception as e:
                    logger.debug(f"Stream query log skipped: {e}")

            yield _sse_event("done", {})

        except Exception as e:
            logger.error(f"Error during query stream: {e}", exc_info=True)
            yield _sse_event("error", {"message": str(e)})
            yield _sse_event("done", {})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
