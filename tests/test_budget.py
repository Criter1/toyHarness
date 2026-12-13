from concurrent.futures import ThreadPoolExecutor

import pytest

from loola_agent.agent.budget import BudgetExhausted, OutputBudget


def test_reasoning_is_not_counted_twice_and_reserve_is_available():
    budget = OutputBudget(100, 20)
    claimed = budget.claim(90)
    assert claimed == 80
    budget.settle(
        claimed, {"completion_tokens": 80, "completion_tokens_details": {"reasoning_tokens": 70}}
    )
    with pytest.raises(BudgetExhausted):
        budget.claim(1)
    assert budget.claim(50, final=True) == 20


def test_concurrent_claims_cannot_oversubscribe():
    budget = OutputBudget(100)

    def claim(_):
        try:
            return budget.claim(60)
        except BudgetExhausted:
            return 0

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(claim, range(8))) == 100


def test_unknown_usage_is_charged_conservatively():
    budget = OutputBudget(100)
    claimed = budget.claim(50)
    with pytest.raises(ValueError):
        budget.settle(claimed, None)
    assert budget.spent == 50
