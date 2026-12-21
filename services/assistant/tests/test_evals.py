"""The labeled evaluation suite with perfect extraction (the oracle): every case must end exactly as labeled.
This gates the planner and policy in CI; real-model runs are measured separately (python -m evals.run)."""

from __future__ import annotations

from evals.cases import CASES
from evals.run import evaluate, summarise


async def test_oracle_suite_is_fully_correct() -> None:
    rows = await evaluate(CASES)
    failures = {
        r["id"]: {k: r[k] for k in ("wrong", "missed", "unsafe", "question", "invalid_actions", "error")}
        for r in rows
        if not r["passed"]
    }
    assert not failures, failures
    summary = summarise(rows)
    assert summary["precision"] == 1.0 and summary["recall"] == 1.0
    assert summary["unsafe_changes"] == 0 and summary["invalid_actions"] == 0
    assert summary["clarification_accuracy"] == 1.0 and summary["over_clarification_rate"] == 0.0


def test_suite_is_balanced() -> None:
    asks_or_abstains = [c for c in CASES if c.question or (c.must_not_fill and not c.expect)]
    assert len(CASES) >= 30
    assert 0.25 <= len(asks_or_abstains) / len(CASES) <= 0.6
    assert {c.form for c in CASES} == {"overview", "overview_b", "technical", "commercial", "commercial_b"}
