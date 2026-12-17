"""Minimal OpenRouter chat-completions client with tool calling (OpenAI-compatible).

No framework: one HTTP call, so it is easy to read, mock and meter.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import httpx

URL = "https://openrouter.ai/api/v1/chat/completions"


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    log: list = field(default_factory=list)


class OpenRouterLLM:
    def __init__(self, api_key: str, model: str, client: httpx.AsyncClient | None = None):
        self.api_key = api_key
        self.model = model
        self.client = client or httpx.AsyncClient(timeout=120)
        self.usage = Usage()

    async def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        t0 = time.monotonic()
        # Free models are often rate-limited (429) or briefly down (5xx): retry with backoff.
        for attempt, wait in enumerate((0, 3, 8, 15)):
            if wait:
                await asyncio.sleep(wait)
            r = await self.client.post(URL, headers={
                "Authorization": f"Bearer {self.api_key}",
                "X-Title": "Damodi trip agent",
            }, json={
                "model": self.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "temperature": 0,
                "usage": {"include": True},
            })
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            retryable = r.status_code == 429 or r.status_code >= 500 or (
                r.status_code == 200 and "choices" not in body)
            if not retryable:
                break
        dt = time.monotonic() - t0
        if r.status_code == 429:
            raise RuntimeError(f"The model '{self.model}' is busy (rate-limited) even after retries. "
                               "Try again in a minute, or set OPENROUTER_MODEL to another model.")
        if r.status_code >= 400:
            raise RuntimeError(f"OpenRouter {r.status_code}: {r.text[:300]}")
        if "choices" not in body:
            raise RuntimeError(f"OpenRouter error: {str(body)[:300]}")
        u = body.get("usage") or {}
        self.usage.calls += 1
        self.usage.prompt_tokens += u.get("prompt_tokens", 0)
        self.usage.completion_tokens += u.get("completion_tokens", 0)
        self.usage.cost_usd += float(u.get("cost") or 0)
        self.usage.seconds += dt
        return body["choices"][0]["message"]
