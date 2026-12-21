"""Contract drift guard: the committed contracts must match what the code generates.

If this fails, run `python -m app.cli export-contracts` and then `npm run gen:api` in frontend/.
"""

from __future__ import annotations

from pathlib import Path

from app.cli import export_contracts
from app.core.config import get_settings


def test_committed_contracts_match_the_code(tmp_path: Path) -> None:
    settings = get_settings()
    for generated in export_contracts(settings, out_dir=tmp_path):
        committed = settings.contracts_dir / generated.relative_to(tmp_path)
        assert committed.exists(), f"missing contract {committed}"
        assert committed.read_text() == generated.read_text(), f"{committed.name} is out of date"
