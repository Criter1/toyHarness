"""Model-correctable errors are data; infrastructure failures remain exceptions."""


def tool_error(code, message, *, retryable=False, restored=False):
    return {
        "isError": True,
        "error": {"code": code, "message": str(message), "retryable": retryable},
        "state_restored": restored,
    }


def failed(result):
    return bool(result.get("isError") or result.get("error") or result.get("exit_code", 0))


def feedback(result, structured):
    """Optional richer model guidance; validation and error detection always remain."""
    if not failed(result):
        return result
    raw = result.get("error")
    if isinstance(raw, dict):
        code, message = raw.get("code", "tool_failed"), raw.get("message", "Tool failed")
    else:
        code = str(raw or "command_failed")
        message = result.get("message") or f"Command exited with code {result.get('exit_code')}"
    if not structured:
        return {**result, "error": code, "message": message}
    return {
        **result,
        "isError": True,
        "error": {
            "code": code,
            "message": message,
            "owner": "harness" if "timeout" in code else "model",
            "model_correctable": True,
            "retryable": False,
            "guidance": "Inspect the error and current state, then correct the arguments or command. Do not repeat an unchanged failing action.",
        },
    }
