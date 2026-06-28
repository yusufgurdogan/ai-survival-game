"""Thin async client for nano-gpt's OpenAI-compatible chat/completions endpoint."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
import httpx


class NanoGPTError(Exception):
    pass


def _is_anthropic(model_id: str) -> bool:
    m = model_id.lower()
    return m.startswith("anthropic/") or m.startswith("claude-")


@dataclass
class ChatResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0       # cache hits (read)
    cache_creation_tokens: int = 0     # cache writes
    cost_usd: float = 0.0
    raw_usage: dict | None = None

    def fresh_input_tokens(self) -> int:
        # tokens that weren't a cache hit
        return max(0, self.input_tokens - self.cached_input_tokens)


class NanoGPTClient:
    def __init__(self, api_key: str | None = None, base_url: str | None = None, timeout: float = 90.0):
        self.api_key = api_key or os.environ["NANOGPT_API_KEY"]
        self.base_url = (base_url or os.environ.get("NANOGPT_BASE_URL", "https://nano-gpt.com/api/v1")).rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict],
        max_tokens: int = 600,
        temperature: float = 0.9,
        retries: int = 2,
    ) -> ChatResult:
        """Returns ChatResult(text, usage). Raises NanoGPTError on persistent failure.

        Prompt caching: nano-gpt caches OpenAI / Gemini / open-source routes
        implicitly, but Anthropic requires opt-in. We mark the largest stable
        prefix (everything except the brand-new user message) as cacheable on
        every Anthropic call, so each tick partially hits and writes a slightly
        larger cache for the next tick. 5-minute TTL covers the ~10-12s gap.
        """
        payload: dict = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if _is_anthropic(model) and len(messages) >= 1:
            cut = max(0, len(messages) - 2)
            payload["promptCaching"] = {
                "enabled": True,
                "ttl": "5m",
                "cutAfterMessageIndex": cut,
            }
        # Different error classes get different retry policies:
        #   429 (rate limit): respect Retry-After if present, else exp backoff
        #     starting 4s, capped at 30s. Allow extra retries since the server
        #     is just asking us to slow down.
        #   5xx: small linear backoff, default retry count.
        #   4xx (other): don't retry — won't help.
        last_err: Exception | None = None
        max_attempts = retries + 1
        rate_limit_extra_retries = 3   # on top of `retries` for 429
        attempt = 0
        while attempt < max_attempts:
            try:
                r = await self._client.post(f"{self.base_url}/chat/completions", json=payload)
                status = r.status_code
                if status == 429:
                    body_snip = r.text[:200]
                    retry_after = 0.0
                    try:
                        retry_after = float(r.headers.get("retry-after") or 0)
                    except ValueError:
                        retry_after = 0.0
                    delay = retry_after if retry_after > 0 else min(30.0, 4.0 * (2 ** attempt))
                    # Bump max_attempts so 429s get extra chances.
                    max_attempts = max(max_attempts, retries + 1 + rate_limit_extra_retries)
                    last_err = NanoGPTError(f"429 rate limit: {body_snip}")
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(delay)
                        attempt += 1
                        continue
                    raise NanoGPTError(
                        f"chat failed for {model}: 429 rate limit after {attempt + 1} attempts; {body_snip}"
                    )
                if status >= 500:
                    body_snip = r.text[:200]
                    last_err = NanoGPTError(f"transient {status}: {body_snip}")
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(1.5 * (attempt + 1))
                        attempt += 1
                        continue
                    raise NanoGPTError(
                        f"chat failed for {model}: {status} after {attempt + 1} attempts; {body_snip}"
                    )
                if status != 200:
                    # 4xx other than 429 — won't help to retry.
                    raise NanoGPTError(f"http {status}: {r.text[:300]}")
                data = r.json()
                msg = data.get("choices", [{}])[0].get("message", {}) or {}
                content = msg.get("content")
                if content is None:
                    # some thinking models stream reasoning into a separate field; fall back to empty
                    content = ""
                usage = data.get("usage", {}) or {}
                pricing = data.get("x_nanogpt_pricing", {}) or {}
                # Extract cache stats — naming varies across providers, normalize here.
                in_tok  = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
                out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
                cached  = int(
                    usage.get("cache_read_input_tokens")
                    or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                    or 0
                )
                cache_w = int(usage.get("cache_creation_input_tokens") or 0)
                cost    = float(pricing.get("cost") or 0.0) + float(pricing.get("cacheCost") or 0.0)
                return ChatResult(
                    text=str(content).strip(),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_input_tokens=cached,
                    cache_creation_tokens=cache_w,
                    cost_usd=cost,
                    raw_usage=usage,
                )
            except httpx.RequestError as e:
                last_err = e
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    attempt += 1
                    continue
                err_str = str(e).strip() or type(e).__name__
                raise NanoGPTError(f"chat failed for {model}: {err_str}") from e
            except NanoGPTError:
                # 4xx-other path: re-raise without retrying
                raise
        err_str = str(last_err).strip() or (type(last_err).__name__ if last_err else "unknown")
        raise NanoGPTError(f"chat failed for {model}: {err_str}")
