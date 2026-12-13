"""Thread-safe output accounting shared by foreground and compaction requests."""

from threading import Lock


class BudgetExhausted(RuntimeError):
    pass


class OutputBudget:
    def __init__(self, limit=None, reserve=0):
        self.limit, self.reserve = limit, reserve
        self.spent = 0
        self.pending = 0
        self.lock = Lock()

    def claim(self, requested, *, final=False):
        with self.lock:
            available = (
                requested
                if self.limit is None
                else self.limit - self.spent - self.pending - (0 if final else self.reserve)
            )
            amount = min(requested, available)
            if amount <= 0:
                raise BudgetExhausted("Output-token budget exhausted")
            self.pending += amount
            return amount

    def settle(self, claimed, usage):
        # completion_tokens already includes reasoning_tokens on OpenAI-compatible servers.
        actual = (usage or {}).get("completion_tokens")
        with self.lock:
            self.pending -= claimed
            if not isinstance(actual, int) or actual < 0:
                self.spent += claimed  # conservative: never silently grant free output
                raise ValueError("Missing or invalid completion_tokens in model usage")
            self.spent += actual
            if actual > claimed:
                raise ValueError("Server exceeded reserved output-token allowance")

    def release(self, claimed):
        with self.lock:
            self.pending -= claimed

    def snapshot(self):
        with self.lock:
            return {
                "limit": self.limit,
                "reserve": self.reserve,
                "spent": self.spent,
                "pending": self.pending,
            }

    def restore(self, state):
        with self.lock:
            if state["limit"] != self.limit:
                raise ValueError("Cannot resume with changed token budget")
            # Unknown in-flight requests may have generated their whole allowance.
            self.spent = state["spent"] + state.get("pending", 0)
            self.pending = 0
