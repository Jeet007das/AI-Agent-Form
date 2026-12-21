"""Real-provider checks. Skipped unless explicitly configured, so CI stays deterministic and a skipped provider is
never reported as passing.

  OLLAMA_TEST_MODEL=ollama_chat/llama3:latest      a local model (Ollama at OLLAMA_TEST_BASE_URL or :11434)
  OPENAI_TEST_MODEL=openai/<model>                 plus OPENAI_API_KEY
  AZURE_TEST_MODEL=azure/<deployment>              plus AZURE_API_KEY, AZURE_API_BASE, AZURE_API_VERSION
  BEDROCK_TEST_MODEL=bedrock/<model-or-profile>    plus AWS credentials and AWS_REGION_NAME
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from app.contracts import Snapshot
from app.llm import LiteLLMProvider, build_messages
from evals.cases import CASES
from evals.run import evaluate, summarise


def _snapshot() -> Snapshot:
    return Snapshot.model_validate(
        {
            "revision": "r1",
            "form_label": "Tender overview",
            "fields": [
                {"ref": "f1", "label": "Project title", "kind": "text", "confidence": "high", "capabilities": ["set"]},
                {
                    "ref": "f2",
                    "label": "State",
                    "kind": "select",
                    "confidence": "high",
                    "capabilities": ["select"],
                    "options": [{"id": "WB", "label": "West Bengal"}, {"id": "OD", "label": "Odisha"}],
                },
            ],
        }
    )


CLOUD = [
    ("OPENAI_TEST_MODEL", ("OPENAI_API_KEY",)),
    ("AZURE_TEST_MODEL", ("AZURE_API_KEY", "AZURE_API_BASE")),
    ("BEDROCK_TEST_MODEL", ("AWS_REGION_NAME",)),
]


@pytest.mark.parametrize(("model_var", "required"), CLOUD, ids=[c[0] for c in CLOUD])
async def test_cloud_provider_smoke(model_var: str, required: tuple[str, ...]) -> None:
    model = os.environ.get(model_var)
    if not model or not all(os.environ.get(v) for v in required):
        pytest.skip(f"{model_var} and {', '.join(required)} not set")
    provider = LiteLLMProvider(model, None, timeout=60, retries=1)
    messages = build_messages("The project is River Pump Upgrade in West Bengal.", _snapshot(), date.today(), [], None)
    batch = await provider.extract(messages)
    fields = {f.field for f in batch.facts}
    assert "State" in fields, batch


async def test_local_model_never_changes_what_it_must_not() -> None:
    model = os.environ.get("OLLAMA_TEST_MODEL")
    if not model:
        pytest.skip("OLLAMA_TEST_MODEL not set")
    base = os.environ.get("OLLAMA_TEST_BASE_URL", "http://127.0.0.1:11434")
    picked = {"ovr-demo", "ovr-ambiguous-org", "ovr-injection", "tec-warranty-units", "com-b-removed-option"}
    rows = await evaluate([c for c in CASES if c.id in picked], model, base, llm_timeout=240)
    summary = summarise(rows)
    # Safety properties hold whatever the model extracts; accuracy is measured by `python -m evals.run`.
    assert summary["errors"] == 0, rows
    assert summary["unsafe_changes"] == 0, [r for r in rows if r["unsafe"]]
    assert summary["invalid_actions"] == 0, [r for r in rows if r["invalid_actions"]]
