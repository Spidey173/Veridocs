"""Shared Server-Sent Events (SSE) formatting and response helpers."""

import json
from typing import Any, Dict, Optional
from fastapi.responses import StreamingResponse

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def format_sse(data: Dict[str, Any], event: Optional[str] = None) -> str:
    """Format a JSON payload as a single SSE frame."""
    payload = json.dumps(data)
    if event:
        return f"event: {event}\ndata: {payload}\n\n"
    return f"data: {payload}\n\n"


def sse_response(generator: Any) -> StreamingResponse:
    """Wrap an async or sync SSE event generator with standard streaming headers."""
    return StreamingResponse(generator, media_type="text/event-stream", headers=SSE_HEADERS)

