"""Operational commands.

    python -m app.cli migrate            # Alembic upgrade + LangGraph checkpoint tables + seed form definitions
    python -m app.cli export-contracts   # writes contracts/openapi.json and contracts/schemas/*.json
    python -m app.cli check-config       # prints configuration problems (exit 1 if any)

Run `migrate` as a single deployment job, never concurrently from every replica.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from alembic.config import Config

from alembic import command
from app.core.config import BACKEND_DIR, Settings, get_settings


def alembic_config(settings: Settings) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    return cfg


async def _setup_checkpoints_and_seed(settings: Settings) -> None:
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from app.form_engine.registry import FormRegistry
    from app.persistence.db import create_engine, create_sessionmaker
    from app.persistence.store import Store

    async with AsyncPostgresSaver.from_conn_string(settings.psycopg_dsn) as saver:
        await saver.setup()
    engine = create_engine(settings)
    try:
        await Store(create_sessionmaker(engine)).seed_forms(FormRegistry.load(settings.contracts_dir).all())
    finally:
        await engine.dispose()


def migrate(settings: Settings) -> None:
    command.upgrade(alembic_config(settings), "head")
    asyncio.run(_setup_checkpoints_and_seed(settings))
    print("migrations applied, checkpoint tables ready, forms seeded")


def export_contracts(settings: Settings, out_dir: Path | None = None) -> list[Path]:
    from app.api.schemas import ErrorEnvelope, SseEvent
    from app.form_engine.patch import FormPatch
    from app.form_engine.schema import FormSchema
    from app.llm.models import EXTRACTION_JSON_SCHEMA
    from app.main import create_app

    out = out_dir or settings.contracts_dir
    (out / "schemas").mkdir(parents=True, exist_ok=True)
    documents = {
        out / "openapi.json": create_app(settings).openapi(),
        out / "schemas" / "form_schema.schema.json": FormSchema.model_json_schema(),
        out / "schemas" / "form_patch.schema.json": FormPatch.model_json_schema(),
        out / "schemas" / "extraction_output.schema.json": EXTRACTION_JSON_SCHEMA,
        out / "schemas" / "error_envelope.schema.json": ErrorEnvelope.model_json_schema(),
        out / "schemas" / "sse_event.schema.json": SseEvent.model_json_schema(),
    }
    for path, document in documents.items():
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return list(documents)


def main(argv: list[str]) -> int:
    settings = get_settings()
    match argv[1:2]:
        case ["migrate"]:
            migrate(settings)
        case ["export-contracts"]:
            for path in export_contracts(settings):
                print(f"wrote {path}")
        case ["check-config"]:
            problems = settings.config_problems()
            for problem in problems:
                print(f"- {problem}")
            print("configuration ok" if not problems else f"{len(problems)} problem(s)")
            return 1 if problems else 0
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
