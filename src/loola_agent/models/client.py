"""OpenAI-compatible client. Transport retries never replay tool execution."""

import os
import time

import httpx

from loola_agent.config import ModelConfig


class ContextLimit(RuntimeError):
    pass


class ModelClient:
    def __init__(self, config: ModelConfig):
        self.config = config
        self.http = httpx.Client(
            base_url=config.base_url.rstrip("/"),
            headers={"Authorization": "Bearer " + os.environ.get("LLM_API_KEY", "EMPTY")},
            timeout=config.request_timeout_seconds,
        )

    def close(self):
        self.http.close()

    def count_tokens(self, messages, tools, remaining_seconds):
        endpoint = self.config.base_url.rstrip("/").removesuffix("/v1") + "/tokenize"
        payload = {
            "model": self.config.name,
            "messages": messages,
            "tools": tools,
            "add_generation_prompt": True,
            "chat_template_kwargs": {
                "enable_thinking": True,
                "preserve_thinking": True,
                "reasoning_effort": self.config.reasoning_effort,
            },
        }
        started = time.monotonic()
        for attempt in range(3):
            remaining = remaining_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError("Task deadline exceeded during token counting")
            try:
                response = self.http.post(endpoint, json=payload, timeout=min(30, remaining))
                if (response.status_code == 429 or response.status_code >= 500) and attempt < 2:
                    try:
                        delay = min(
                            30, max(0, float(response.headers.get("Retry-After", 2**attempt)))
                        )
                    except ValueError:
                        delay = 2**attempt
                    time.sleep(min(delay, remaining))
                    continue
                response.raise_for_status()
                return response.json()["count"]
            except httpx.TransportError:
                if attempt == 2:
                    raise
                time.sleep(min(2**attempt, remaining))
        raise RuntimeError("Exhausted token-count retries")

    def complete(
        self,
        messages,
        tools,
        seed,
        remaining_seconds,
        *,
        max_output_tokens=None,
        final=False,
        schema=None,
        emit=None,
        on_uncertain_retry=None,
    ):
        payload = {
            "model": self.config.name,
            "messages": messages,
            "tools": tools,
            "tool_choice": "none" if final else "auto",
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "top_k": self.config.top_k,
            "seed": seed,
            "max_tokens": max_output_tokens or self.config.max_output_tokens,
            "chat_template_kwargs": {
                "enable_thinking": True,
                "preserve_thinking": True,
                "reasoning_effort": self.config.reasoning_effort,
            },
        }
        if final:
            payload["chat_template_kwargs"]["enable_thinking"] = False
        if not tools:
            payload.pop("tools")
            payload.pop("tool_choice")
        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "agent_memory", "strict": True, "schema": schema},
            }
            payload["chat_template_kwargs"]["enable_thinking"] = False
        if emit:
            emit({"type": "model_request", "payload": payload})
        started = time.monotonic()
        for attempt in range(3):
            remaining = remaining_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError("Task deadline exceeded during model request")
            try:
                response = self.http.post(
                    "/chat/completions",
                    json=payload,
                    timeout=min(self.config.request_timeout_seconds, remaining),
                )
                if response.status_code == 400:
                    detail = response.text.lower()
                    if any(
                        term in detail
                        for term in (
                            "context length",
                            "maximum context",
                            "max_model_len",
                            "too many tokens",
                        )
                    ):
                        raise ContextLimit(response.text[:1000])
                if (response.status_code == 429 or response.status_code >= 500) and attempt < 2:
                    delay = response.headers.get("Retry-After", str(2**attempt))
                    try:
                        delay = min(30, max(0, float(delay)))
                    except ValueError:
                        delay = 2**attempt
                    if emit:
                        emit(
                            {
                                "type": "model_retry",
                                "attempt": attempt + 1,
                                "status": response.status_code,
                                "delay": delay,
                            }
                        )
                    if response.status_code >= 500 and on_uncertain_retry:
                        payload["max_tokens"] = on_uncertain_retry()
                    time.sleep(min(delay, max(0, remaining)))
                    continue
                response.raise_for_status()
                result = response.json()
                return result, time.monotonic() - started, attempt + 1
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise
                if emit:
                    emit(
                        {"type": "model_retry", "attempt": attempt + 1, "error": type(exc).__name__}
                    )
                if on_uncertain_retry:
                    payload["max_tokens"] = on_uncertain_retry()
                time.sleep(min(2**attempt, max(0, remaining)))
        raise RuntimeError("Exhausted model retries")
