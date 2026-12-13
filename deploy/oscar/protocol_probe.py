"""Check chat and a complete tool exchange without executing host commands."""

import json
import sys
from pathlib import Path

from probe import MODEL, post

output = Path(sys.argv[1])
output.parent.mkdir(parents=True, exist_ok=True)
common = {
    "model": MODEL,
    "temperature": 0,
    "max_tokens": 256,
    "chat_template_kwargs": {"enable_thinking": False},
}
reply = post(
    "/v1/chat/completions",
    {
        **common,
        "messages": [{"role": "user", "content": "What is 17 + 25? Reply with the number only."}],
    },
)
chat_ok = reply["choices"][0]["message"].get("content", "").strip() == "42"
tools = [
    {
        "type": "function",
        "function": {
            "name": "add",
            "description": "Add two integers.",
            "parameters": {
                "type": "object",
                "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                "required": ["a", "b"],
                "additionalProperties": False,
            },
        },
    }
]
messages = [
    {"role": "user", "content": "Use the add tool to calculate 7 + 5. Then give the number only."}
]
result = post(
    "/v1/chat/completions",
    {**common, "messages": messages, "tools": tools, "tool_choice": "required"},
)
message = result["choices"][0]["message"]
calls = message.get("tool_calls") or []
tool_ok = len(calls) == 1 and calls[0]["function"]["name"] == "add"
if tool_ok:
    arguments = json.loads(calls[0]["function"]["arguments"])
    tool_ok = arguments == {"a": 7, "b": 5}
if tool_ok:
    messages.append(message)
    messages.append({"role": "tool", "tool_call_id": calls[0]["id"], "content": "12"})
    follow = post(
        "/v1/chat/completions",
        {**common, "messages": messages, "tools": tools, "tool_choice": "none"},
    )
    tool_ok = follow["choices"][0]["message"].get("content", "").strip() == "12"
summary = {
    "chat_ok": chat_ok,
    "tool_roundtrip_ok": tool_ok,
    "chat_usage": reply.get("usage"),
    "tool_usage": result.get("usage"),
}
output.write_text(json.dumps(summary, indent=2))
print(json.dumps(summary))
if not (chat_ok and tool_ok):
    raise SystemExit("Protocol check failed")
