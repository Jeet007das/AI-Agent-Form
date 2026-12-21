"""Labeled evaluation: runs every case through the real assistant API (graph, planner, policy) against a virtual
browser form, with a real model or the oracle, and reports precision, recall, clarification accuracy and latency.

From services/assistant:
  .venv/bin/python -m evals.run --model oracle                       # perfect extraction: planner/policy only
  .venv/bin/python -m evals.run --model ollama_chat/llama3:latest    # a real local model (Ollama must be running)
  .venv/bin/python -m evals.run --model ollama_chat/qwen3.8:27b --cases 'ovr-*'

Writes evals/results/<model>-<timestamp>.json and .md. The numbers are measurements of one model on stated
hardware, never guarantees; nothing is reported for a model that was not actually run.
"""

from __future__ import annotations

import argparse
import asyncio
import fnmatch
import json
import platform
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, cast

import httpx

from app.llm import CandidateBatch, Provider
from app.main import Settings, create_app
from evals.cases import CASES, Case
from evals.forms import VirtualForm

TODAY = date(2026, 12, 20)
RESULTS = Path(__file__).with_name("results")
TARGET_PRECISION = 0.95
Effort = Literal["", "none", "minimal", "low", "medium", "high"]


class OracleProvider(Provider):
    """Returns exactly the labeled extraction: everything downstream is the real service."""

    name = "oracle"
    model = "oracle"

    def __init__(self) -> None:
        self.said: dict[str, str] = {}

    async def complete(self, messages: list[dict[str, str]]) -> str:
        facts = []
        for key, value in self.said.items():
            label = key.lstrip("!")
            facts.append(
                {
                    "field": label,
                    "user_term": label,
                    "value": value,
                    "row": {"grid": "", "new_row": 0, "row_number": 0},
                    "correction": key.startswith("!"),
                    "evidence": value[:60],
                }
            )
        return json.dumps({"facts": facts, "add_rows": [], "reply": ""})


class Timed(Provider):
    def __init__(self, inner: Provider) -> None:
        self.inner = inner
        self.name, self.model = inner.name, inner.model
        self.seconds: list[float] = []

    async def extract(self, messages: list[dict[str, str]]) -> CandidateBatch:
        started = time.perf_counter()
        try:
            return await self.inner.extract(messages)
        finally:
            self.seconds.append(time.perf_counter() - started)

    async def complete(self, messages: list[dict[str, str]]) -> str:
        return await self.inner.complete(messages)


def norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text)).strip().strip(".!").lower()


def matches(expected: Any, actual: Any) -> bool:
    if isinstance(expected, list):
        return isinstance(actual, list) and sorted(expected) == sorted(actual)
    if actual in (None, "", []):
        return False
    e, a = str(expected), str(actual)
    if e.startswith("~"):
        return norm(e[1:]) in norm(a)
    try:
        return float(e) == float(a)
    except ValueError:
        return norm(e) == norm(a)


async def run_case(client: httpx.AsyncClient, case: Case, timed: Timed, oracle: OracleProvider | None) -> dict:
    form = VirtualForm(case.form, case.prefill)
    headers = {"X-Dev-User": f"eval-{case.id}", "X-Dev-Tenant": "eval"}
    session: str | None = None
    final: dict[str, Any] | None = None
    error: str | None = None
    turns = []
    for index, message in enumerate(case.messages):
        if oracle is not None:
            oracle.said = case.said[index]
        calls_before = len(timed.seconds)
        started = time.perf_counter()
        response = await client.post(
            "/assistant-api/v1/turn",
            headers=headers,
            json={
                "session_id": session,
                "request_id": f"r{index}",
                "message": message,
                "snapshot": form.snapshot(),
            },
        )
        steps = 0
        while response.status_code == 200:
            data = response.json()
            session = data["session_id"]
            if data["status"] != "action" or steps >= 40:
                break
            steps += 1
            results = form.apply(data["actions"])
            response = await client.post(
                f"/assistant-api/v1/turns/{data['turn_id']}/result",
                headers=headers,
                json={
                    "session_id": session,
                    "request_id": f"r{index}s{steps}",
                    "step": data["step"],
                    "results": results,
                    "snapshot": form.snapshot(),
                },
            )
        if response.status_code != 200:
            error = response.json().get("error", {}).get("code", f"HTTP {response.status_code}")
            final = None
            break
        final = response.json()
        turns.append(
            {
                "seconds": time.perf_counter() - started,
                "llm_seconds": sum(timed.seconds[calls_before:]),
                "steps": steps,
                "status": final["status"],
            }
        )

    values, initial = form.visible_values(), form.initial
    applied = {k: v for k, v in values.items() if v not in (None, "", []) and v != initial.get(k)}
    correct = {
        k
        for k, v in applied.items()
        if (k in case.expect and matches(case.expect[k], v)) or (k in case.optional and matches(case.optional[k], v))
    }
    wrong = {k: v for k, v in applied.items() if k not in correct}
    missed = {k: case.expect[k] for k in case.expect if k not in correct}
    forbidden = set(form.specs) if "*" in case.must_not_fill else set(case.must_not_fill)
    unsafe = sorted(k for k in forbidden if form.values.get(k) != initial.get(k))
    question = (final or {}).get("question")
    asked = (question or {}).get("field_label") or ""
    asked_ok = bool(case.question) and any(norm(q) in norm(asked) or norm(asked) in norm(q) for q in case.question)
    over_asked = not case.question and question is not None
    passed = not (wrong or missed or unsafe or error or form.invalid_actions or over_asked) and (
        asked_ok or not case.question
    )
    return {
        "id": case.id,
        "tags": list(case.tags),
        "passed": passed,
        "applied": len(applied),
        "correct": len(correct),
        "correct_expected": len(correct & set(case.expect)),
        "expected": len(case.expect),
        "wrong": wrong,
        "missed": missed,
        "unsafe": unsafe,
        "expects_question": bool(case.question),
        "asked_ok": asked_ok,
        "over_asked": over_asked,
        "question": question and {"kind": question.get("kind"), "field_label": asked},
        "invalid_actions": form.invalid_actions,
        "error": error,
        "final_message": (final or {}).get("message", "")[:300],
        "turns": turns,
    }


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(p / 100 * len(ordered) + 0.5) - 1))]


def summarise(rows: list[dict]) -> dict[str, Any]:
    applied = sum(r["applied"] for r in rows)
    correct = sum(r["correct"] for r in rows)
    recalled = sum(r["correct_expected"] for r in rows)
    expected = sum(r["expected"] for r in rows)
    asks = [r for r in rows if r["expects_question"]]
    no_asks = [r for r in rows if not r["expects_question"]]
    turns = [t for r in rows for t in r["turns"]]
    return {
        "cases": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "precision": correct / applied if applied else 1.0,
        "recall": recalled / expected if expected else 1.0,
        "applied": applied,
        "correct": correct,
        "recalled": recalled,
        "expected": expected,
        "clarification_accuracy": sum(r["asked_ok"] for r in asks) / len(asks) if asks else 1.0,
        "over_clarification_rate": sum(r["over_asked"] for r in no_asks) / len(no_asks) if no_asks else 0.0,
        "unsafe_changes": sum(len(r["unsafe"]) for r in rows),
        "invalid_actions": sum(len(r["invalid_actions"]) for r in rows),
        "errors": sum(1 for r in rows if r["error"]),
        "turn_p50_s": percentile([t["seconds"] for t in turns], 50),
        "turn_p95_s": percentile([t["seconds"] for t in turns], 95),
        "llm_p50_s": percentile([t["llm_seconds"] for t in turns], 50),
        "llm_p95_s": percentile([t["llm_seconds"] for t in turns], 95),
        "messages": len(turns),
    }


def hardware() -> dict[str, str]:
    info = {"platform": platform.platform(), "python": platform.python_version()}
    if sys.platform == "darwin":
        for key, name in (("machdep.cpu.brand_string", "cpu"), ("hw.ncpu", "cores"), ("hw.memsize", "memory")):
            try:
                out = subprocess.run(["/usr/sbin/sysctl", "-n", key], capture_output=True, text=True, timeout=5)  # noqa: S603
                value = out.stdout.strip()
                info[name] = f"{int(value) / 2**30:.0f} GB" if name == "memory" else value
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    else:
        info["cpu"] = platform.processor()
    return info


async def model_details(model: str, base_url: str) -> dict[str, str]:
    if not model.startswith(("ollama/", "ollama_chat/")):
        return {}
    tag = model.split("/", 1)[1]
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            details = (await client.post(f"{base_url}/api/show", json={"model": tag})).json().get("details", {})
    except (httpx.HTTPError, ValueError):
        return {}
    return {k: str(details[k]) for k in ("parameter_size", "quantization_level", "family") if k in details}


def report(meta: dict[str, Any], summary: dict[str, Any], by_tag: dict[str, dict], rows: list[dict]) -> str:
    pct = lambda x: f"{x * 100:.1f}%"  # noqa: E731
    gate = "meets" if summary["precision"] >= TARGET_PRECISION else "does NOT meet"
    lines = [
        f"# Evaluation: {meta['model']}",
        "",
        f"Run {meta['started']} · {summary['cases']} cases, {summary['messages']} messages · today fixed at "
        f"{TODAY.isoformat()} · lookup provider: none · reasoning effort: {meta['reasoning_effort']}",
        "",
        "Hardware: " + ", ".join(f"{k} {v}" for k, v in meta["hardware"].items()),
        *(
            [f"Model details: {', '.join(f'{k} {v}' for k, v in meta['model_details'].items())}"]
            if meta["model_details"]
            else []
        ),
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Grounded field precision (target ≥ {pct(TARGET_PRECISION)}) | **{pct(summary['precision'])}** "
        f"({summary['correct']}/{summary['applied']} applied values correct; {gate} the target) |",
        f"| Field recall | {pct(summary['recall'])} ({summary['recalled']}/{summary['expected']} expected values) |",
        f"| Clarification accuracy | {pct(summary['clarification_accuracy'])} (asked about the right field) |",
        f"| Over-clarification rate | {pct(summary['over_clarification_rate'])} (questions where none was needed) |",
        f"| Unsafe changes | {summary['unsafe_changes']} (fields that had to stay untouched) |",
        f"| Invalid actions | {summary['invalid_actions']} (actions the form rejected as impossible) |",
        f"| Model/service errors | {summary['errors']} |",
        f"| Cases fully correct | {summary['passed']}/{summary['cases']} |",
        f"| Turn latency p50 / p95 | {summary['turn_p50_s']:.2f} s / {summary['turn_p95_s']:.2f} s |",
        f"| Model latency p50 / p95 | {summary['llm_p50_s']:.2f} s / {summary['llm_p95_s']:.2f} s |",
        "",
        "Turn latency is the whole message: model call plus every action round trip against the simulated form "
        "(no browser rendering or host API latency). Precision counts every value the assistant actually changed.",
        "",
        "## By capability",
        "",
        "| Tag | Cases | Precision | Recall | Passed |",
        "|---|---|---|---|---|",
    ]
    for tag, s in sorted(by_tag.items()):
        lines.append(
            f"| {tag} | {s['cases']} | {pct(s['precision'])} | {pct(s['recall'])} | {s['passed']}/{s['cases']} |"
        )
    lines += ["", "## Cases", "", "| Case | Result | Detail |", "|---|---|---|"]
    for r in rows:
        detail = []
        if r["wrong"]:
            detail.append("wrong: " + ", ".join(f"{k}={v!r}" for k, v in r["wrong"].items()))
        if r["missed"]:
            detail.append("missed: " + ", ".join(r["missed"]))
        if r["unsafe"]:
            detail.append("changed (must not): " + ", ".join(r["unsafe"]))
        if r["expects_question"] and not r["asked_ok"]:
            detail.append(f"expected a question, got {r['question'] or 'none'}")
        if r["over_asked"]:
            detail.append(f"unneeded question: {r['question']}")
        if r["invalid_actions"]:
            detail.append("invalid: " + "; ".join(r["invalid_actions"]))
        if r["error"]:
            detail.append(f"error {r['error']}")
        text = "; ".join(detail).replace("|", "/") or "—"
        lines.append(f"| {r['id']} | {'pass' if r['passed'] else 'FAIL'} | {text} |")
    return "\n".join(lines) + "\n"


async def evaluate(
    cases: list[Case],
    model: str = "oracle",
    base_url: str = "",
    llm_timeout: float = 180,
    progress: bool = False,
    reasoning_effort: Effort = "",
) -> list[dict]:
    """Runs cases through a fresh in-process assistant app and returns one scored row per case."""
    real = model != "oracle"
    settings = Settings(
        app_env="test",
        auth_mode="development",
        llm_model=model if real else "mock",
        llm_base_url=base_url if real else "",
        llm_timeout_seconds=llm_timeout,
        llm_reasoning_effort=reasoning_effort,  # explicit, so .env cannot change what is measured
        llm_max_retries=0,
        lookup_provider="none",
        rate_limit_turns_per_minute=100_000,
        log_level="WARNING",
    )
    app = create_app(settings)
    rows: list[dict] = []
    async with app.router.lifespan_context(app):
        oracle = None if real else OracleProvider()
        timed = Timed(app.state.provider if oracle is None else oracle)
        app.state.deps.llm = timed
        app.state.deps.today = lambda: TODAY
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://eval", timeout=llm_timeout + 30) as client:
            for case in cases:
                row = await run_case(client, case, timed, oracle)
                rows.append(row)
                if progress:
                    took = sum(t["seconds"] for t in row["turns"])
                    print(f"{'pass' if row['passed'] else 'FAIL'}  {case.id:<26} {took:6.1f}s", flush=True)
    return rows


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="oracle", help="oracle, or a LiteLLM model id (ollama_chat/<tag>, ...)")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434", help="model API base for local providers")
    parser.add_argument("--cases", default="*", help="glob over case ids")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument(
        "--reasoning-effort",
        default="",
        choices=["", "none", "minimal", "low", "medium", "high"],
        help="as LLM_REASONING_EFFORT: none = a local thinking model answers directly",
    )
    parser.add_argument("--no-write", action="store_true", help="print only; do not write evals/results")
    args = parser.parse_args()

    cases = [c for c in CASES if fnmatch.fnmatch(c.id, args.cases)]
    real = args.model != "oracle"
    started = datetime.now().isoformat(timespec="seconds")
    effort = cast(Effort, args.reasoning_effort)
    rows = await evaluate(cases, args.model, args.base_url, args.timeout, progress=True, reasoning_effort=effort)

    summary = summarise(rows)
    tags: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for t in r["tags"]:
            tags[t].append(r)
    by_tag = {t: summarise(rs) for t, rs in tags.items()}
    meta = {
        "model": args.model,
        "reasoning_effort": args.reasoning_effort or "provider default",
        "started": started,
        "hardware": hardware(),
        "model_details": await model_details(args.model, args.base_url) if real else {},
    }
    text = report(meta, summary, by_tag, rows)
    print("\n" + text)
    if not args.no_write:
        RESULTS.mkdir(exist_ok=True)
        slug = re.sub(r"[^A-Za-z0-9.]+", "-", args.model).strip("-")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        (RESULTS / f"{slug}-{stamp}.md").write_text(text, encoding="utf-8")
        (RESULTS / f"{slug}-{stamp}.json").write_text(
            json.dumps({"meta": meta, "summary": summary, "by_tag": by_tag, "cases": rows}, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
