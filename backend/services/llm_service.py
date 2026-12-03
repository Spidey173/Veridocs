"""
Universal OpenAI-compatible LLM service for Veridocs.
Works with any hosted OpenAI endpoint (OpenAI, Groq, DeepSeek, etc.) or local Ollama.
No external provider-specific SDK bloat.
"""

import asyncio
import inspect
import re
import threading
import logging
from typing import List, Dict, Any, Optional, AsyncGenerator, Tuple
from openai import OpenAI, AsyncOpenAI

from core.config import get_settings

logger = logging.getLogger(__name__)

_CLIENT_CACHE: Dict[Tuple[str, str], OpenAI] = {}
_ASYNC_CLIENT_CACHE: Dict[Tuple[str, str], AsyncOpenAI] = {}
_CLIENT_CACHE_LOCK = threading.Lock()


def _get_cached_openai_client(base_url: str, api_key: str) -> OpenAI:
    key = (base_url or "", api_key or "not-needed")
    client = _CLIENT_CACHE.get(key)
    if client is not None:
        return client
    with _CLIENT_CACHE_LOCK:
        client = _CLIENT_CACHE.get(key)
        if client is None:
            client = OpenAI(
                base_url=key[0] or None,
                api_key=key[1],
                timeout=30.0,
            )
            _CLIENT_CACHE[key] = client
        return client


def _get_cached_async_openai_client(base_url: str, api_key: str) -> AsyncOpenAI:
    key = (base_url or "", api_key or "not-needed")
    client = _ASYNC_CLIENT_CACHE.get(key)
    if client is not None:
        return client
    with _CLIENT_CACHE_LOCK:
        client = _ASYNC_CLIENT_CACHE.get(key)
        if client is None:
            client = AsyncOpenAI(
                base_url=key[0] or None,
                api_key=key[1],
                timeout=30.0,
            )
            _ASYNC_CLIENT_CACHE[key] = client
        return client


SYSTEM_PROMPT = """You are Veridocs AI, a precise document intelligence assistant.
Rules:
- Answer ONLY using the provided context excerpts and recent conversation history. Never invent facts or extrapolate beyond the text.
- Start with a direct answer first, then provide concise supporting details (short bullets or brief paragraphs).
- Cite every factual statement using bracketed numbers like [1] or [2] corresponding to the numbered context passages. Never use 【1】.
- If the answer cannot be found in the provided excerpts, say exactly: "I couldn't find this in the document." Do not speculate."""


def strip_raw_markers(text: str) -> str:
    """Convert 【1】 to [1] and remove raw citation symbols."""
    text = re.sub(r"【(\d+)】", r"[\1]", text)
    text = re.sub(r"【[^】]*】", "", text)
    return text


class LLMService:
    """Unified OpenAI-compatible LLM client driven by LLM_BASE_URL, LLM_API_KEY, LLM_MODEL."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        settings = get_settings()
        self.api_key = (api_key or settings.LLM_API_KEY or "").strip()
        self.base_url = (base_url or settings.LLM_BASE_URL or "").strip()
        self.model = (model or settings.LLM_MODEL or "").strip()

        # Provider auto-detection for user keys passed at runtime via headers or UI
        if self.api_key and not self.base_url:
            if self.api_key.startswith("gsk_"):
                self.base_url = "https://api.groq.com/openai/v1"
                if not self.model or self.model == "gpt-4o-mini":
                    self.model = "openai/gpt-oss-120b"
            elif self.api_key.startswith("sk-"):
                self.base_url = "https://api.openai.com/v1"
                if not self.model:
                    self.model = "gpt-4o-mini"

        if not self.model:
            self.model = "openai/gpt-oss-120b" if "groq.com" in self.base_url else "gpt-4o-mini"

        self.temperature = settings.LLM_TEMPERATURE
        self.max_tokens = settings.LLM_MAX_TOKENS

        self.client: Optional[OpenAI] = None
        self.async_client: Optional[AsyncOpenAI] = None
        if self.is_configured():
            try:
                self.client = _get_cached_openai_client(self.base_url, self.api_key or "not-needed")
                self.async_client = _get_cached_async_openai_client(self.base_url, self.api_key or "not-needed")
            except Exception as e:
                logger.error(f"Failed to initialize OpenAI client: {e}")
                self.client = None
                self.async_client = None

    def is_configured(self) -> bool:
        """Check if LLM credentials/endpoint are configured."""
        if not self.base_url and not self.api_key:
            return False
        # If localhost/ollama, api_key is optional
        if "localhost" in self.base_url or "127.0.0.1" in self.base_url:
            return True
        return bool(self.api_key and self.api_key != "not-needed")

    def _build_messages(
        self, question: str, chunks: List[Dict[str, Any]], history: Optional[List[Dict[str, str]]] = None
    ) -> List[Any]:
        """Construct messages payload including system prompt, context chunks, and history."""
        context_parts = []
        for i, c in enumerate(chunks):
            src = c.get("source_file", "Document")
            page = c.get("page", 1)
            sec = c.get("section_path") or (c.get("metadata") or {}).get("section_path")
            sec_str = f" | Section: {sec}" if sec else ""
            text = c.get("text", "").strip()
            idx = i + 1
            context_parts.append(f"[{idx}] Document: {src}{sec_str} | Page {page}\n{text}")

        context_str = "\n\n".join(context_parts)
        user_content = f"CONTEXT EXCERPTS:\n{context_str}\n\nQUESTION:\n{question}"

        messages = [{"role": "system", "content": SYSTEM_PROMPT}]

        if history:
            for msg in history[-6:]:
                role = msg.get("role", "user")
                if role in ("user", "assistant"):
                    messages.append({"role": role, "content": msg.get("content", "")})

        messages.append({"role": "user", "content": user_content})
        return messages

    def generate_answer(
        self, question: str, chunks: List[Dict[str, Any]], history: Optional[List[Dict[str, str]]] = None
    ) -> str:
        """Synchronously generate an answer using the configured LLM."""
        if not self.is_configured() or not self.client:
            raise ValueError(
                "No LLM configured. Please set LLM_BASE_URL and LLM_API_KEY in .env, or use the API Key button in the UI."
            )

        messages = self._build_messages(question, chunks, history)
        try:
            extra_body = {}
            if "groq.com" in self.base_url and "gpt-oss" in self.model:
                extra_body["reasoning_format"] = "hidden"
                extra_body["reasoning_effort"] = "low"

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                extra_body=extra_body if extra_body else None,
            )
            raw_answer = response.choices[0].message.content or ""
            return strip_raw_markers(raw_answer)
        except Exception as e:
            logger.error(f"LLM generation failed: {e}")
            raise RuntimeError(f"LLM request failed: {str(e)}") from e

    async def generate_answer_stream(
        self, question: str, chunks: List[Dict[str, Any]], history: Optional[List[Dict[str, str]]] = None
    ) -> AsyncGenerator[str, None]:
        """Stream answer tokens asynchronously from the configured LLM using AsyncOpenAI."""
        if not self.is_configured() or not self.async_client:
            yield (
                "⚠️ **No LLM is configured.**\n\n"
                "To enable streaming answers, configure your credentials in `.env` or click the **API Key** button in the header:\n\n"
                "**Option A: Hosted (Groq / Together / DeepSeek / OpenAI-compatible)**\n"
                "```env\n"
                "LLM_BASE_URL=https://api.groq.com/openai/v1\n"
                "LLM_API_KEY=your_key_here\n"
                "LLM_MODEL=openai/gpt-oss-120b\n"
                "```\n\n"
                "**Option B: Standard OpenAI**\n"
                "```env\n"
                "OPENAI_API_KEY=sk-your-openai-key\n"
                "```\n\n"
                "**Option C: Local Ollama (Zero cost, private)**\n"
                "```env\n"
                "OLLAMA_BASE_URL=http://localhost:11434/v1\n"
                "OLLAMA_MODEL=llama3.2\n"
                "```"
            )
            return

        messages = self._build_messages(question, chunks, history)
        stream: Any = None
        try:
            extra_body = {}
            if "groq.com" in self.base_url and "gpt-oss" in self.model:
                extra_body["reasoning_format"] = "hidden"
                extra_body["reasoning_effort"] = "low"

            stream = await self.async_client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                stream=True,
                extra_body=extra_body if extra_body else None,
            )
            marker_buf = ""
            async for chunk in stream:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        marker_buf += delta.content
                        # Hold trailing incomplete 【... marker until closing 】 arrives
                        open_idx = marker_buf.rfind("【")
                        close_idx = marker_buf.rfind("】")
                        if open_idx != -1 and open_idx > close_idx:
                            if len(marker_buf) - open_idx < 12:
                                emit_part = marker_buf[:open_idx]
                                marker_buf = marker_buf[open_idx:]
                                if emit_part:
                                    cleaned = strip_raw_markers(emit_part)
                                    if cleaned:
                                        yield cleaned
                                continue
                        cleaned_token = strip_raw_markers(marker_buf)
                        marker_buf = ""
                        if cleaned_token:
                            yield cleaned_token
            if marker_buf:
                cleaned_tail = strip_raw_markers(marker_buf)
                if cleaned_tail:
                    yield cleaned_tail
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Streaming failed: {e}")
            yield f"\n\n[Error from LLM provider: {str(e)}]"
        finally:
            if stream is not None:
                close_fn = getattr(stream, "close", None) or getattr(stream, "aclose", None)
                if callable(close_fn):
                    try:
                        res = close_fn()
                        if inspect.isawaitable(res):
                            await res
                    except Exception as close_err:
                        logger.debug(f"Stream cleanup skipped: {close_err}")


def get_llm_service(
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> LLMService:
    return LLMService(base_url=base_url, api_key=api_key, model=model)


def call_llm_json(prompt: str) -> Optional[Any]:
    """Helper to invoke LLM and parse JSON response with graceful fallback."""
    service = get_llm_service()
    if not service.is_configured() or not service.client:
        return None
    try:
        response = service.client.chat.completions.create(
            model=service.model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=1000,
        )
        content = (response.choices[0].message.content or "").strip()
        import json

        if "```" in content:
            m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", content)
            if m:
                content = m.group(1).strip()
        return json.loads(content)
    except Exception as e:
        logger.debug(f"call_llm_json fallback: {e}")
        return None
