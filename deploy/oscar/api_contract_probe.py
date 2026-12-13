"""Inspect token accounting and timing fields without persisting generated text."""

import json
import sys
from pathlib import Path

from probe import MODEL, post

messages = [
    {"role": "system", "content": "You are a coding agent. Use bash to inspect the repository."},
    {"role": "user", "content": "Read README.md."},
]
tools = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Execute a shell command.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    }
]
tokenized = post(
    "/tokenize",
    {
        "model": MODEL,
        "messages": messages,
        "tools": tools,
        "add_generation_prompt": True,
        "chat_template_kwargs": {
            "reasoning_effort": "xhigh",
            "enable_thinking": True,
            "preserve_thinking": True,
        },
    },
)
reply = post(
    "/v1/chat/completions",
    {
        "model": MODEL,
        "messages": [{"role": "user", "content": "What is 2 + 3? Reply with the number only."}],
        "max_tokens": 32,
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    },
)
record = {
    "tokenize_keys": sorted(tokenized),
    "count": tokenized.get("count"),
    "token_array_length": len(tokenized.get("tokens", [])),
    "max_model_len": tokenized.get("max_model_len"),
    "response_keys": sorted(reply),
    "usage": reply.get("usage"),
    "metrics": reply.get("metrics"),
}
Path(sys.argv[1]).write_text(json.dumps(record, indent=2))
print(json.dumps(record, indent=2))
if not record["count"] or record["count"] != record["token_array_length"]:
    raise SystemExit("Tokenize request did not return a consistent count")
