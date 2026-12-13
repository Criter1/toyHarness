"""Exercise xhigh thinking and syntactically validate a small coding response.

This probes serving/protocol only, not benchmark quality. Generated code is never executed here.
"""

import ast
import json
import sys
from pathlib import Path

from probe import MODEL, post

result = post(
    "/v1/chat/completions",
    {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": "Write a Python function named clamp(value, low, high) which returns value limited "
                "to the inclusive interval [low, high]. Raise ValueError if low > high. "
                "Return only Python code, without explanations or markdown fences.",
            }
        ],
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "reasoning_effort": "xhigh",
        "chat_template_kwargs": {"enable_thinking": True, "preserve_thinking": True},
        "max_tokens": 4096,
    },
)
message = result["choices"][0]["message"]
code = (message.get("content") or "").strip()
if code.startswith("```"):
    code = "\n".join(code.splitlines()[1:-1])
try:
    tree = ast.parse(code)
    code_ok = any(isinstance(node, ast.FunctionDef) and node.name == "clamp" for node in tree.body)
except SyntaxError:
    code_ok = False
summary = {
    "reasoning_effort": "xhigh",
    "code_syntax_ok": code_ok,
    "reasoning_present": bool(message.get("reasoning") or message.get("reasoning_content")),
    "usage": result.get("usage"),
    "finish_reason": result["choices"][0]["finish_reason"],
}
Path(sys.argv[1]).write_text(json.dumps(summary, indent=2))
print(json.dumps(summary))
if not code_ok:
    raise SystemExit("Code syntax probe failed")
