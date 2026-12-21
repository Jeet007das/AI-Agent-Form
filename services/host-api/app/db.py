"""Postgres access for the demo host application (master data and submissions)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

SEED = Path(__file__).with_name("seed.json")

SCHEMA = """
CREATE TABLE IF NOT EXISTS master_data (
    kind       text    NOT NULL,
    id         text    NOT NULL,
    label      text    NOT NULL,
    detail     text,
    parent_id  text,
    attrs      jsonb   NOT NULL DEFAULT '{}'::jsonb,
    active     boolean NOT NULL DEFAULT true,
    PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS ix_master_parent ON master_data (kind, parent_id);
CREATE TABLE IF NOT EXISTS submissions (
    id          bigserial   PRIMARY KEY,
    reference   text        NOT NULL UNIQUE,
    form        text        NOT NULL,
    release     text        NOT NULL,
    payload     jsonb       NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_submissions_form ON submissions (form, created_at DESC);
"""


def create_pool(dsn: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        open=False,
        timeout=10,
        kwargs={"autocommit": True, "row_factory": dict_row, "connect_timeout": 5},
    )


async def migrate_and_seed(pool: AsyncConnectionPool) -> int:
    data: dict[str, Any] = json.loads(SEED.read_text(encoding="utf-8"))
    rows = [
        (
            kind,
            item["id"],
            item["label"],
            item.get("detail"),
            item.get("parent"),
            Jsonb(item.get("attrs", {})),
            item.get("active", True),
        )
        for kind, items in data.items()
        if not kind.startswith("_")
        for item in items
    ]
    async with pool.connection() as conn:
        await conn.execute(SCHEMA)
        async with conn.cursor() as cur:
            await cur.executemany(
                """INSERT INTO master_data (kind, id, label, detail, parent_id, attrs, active)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (kind, id) DO UPDATE SET label = EXCLUDED.label, detail = EXCLUDED.detail,
                     parent_id = EXCLUDED.parent_id, attrs = EXCLUDED.attrs, active = EXCLUDED.active""",
                rows,
            )
    return len(rows)


async def lookup(
    pool: AsyncConnectionPool, kind: str, q: str, parent: str | None, limit: int, include_inactive: bool = False
) -> list[dict[str, Any]]:
    clauses = ["kind = %(kind)s"]
    params: dict[str, Any] = {"kind": kind, "limit": limit}
    if not include_inactive:
        clauses.append("active")
    if parent is not None:
        clauses.append("parent_id = %(parent)s")
        params["parent"] = parent
    if q:
        clauses.append("(label ILIKE %(pattern)s OR id ILIKE %(pattern)s OR coalesce(detail, '') ILIKE %(pattern)s)")
        params["pattern"] = "%" + q.replace("%", r"\%").replace("_", r"\_") + "%"
    where = " AND ".join(clauses)  # fixed clause strings only; values are bound parameters
    sql = f"SELECT id, label, detail, parent_id, attrs FROM master_data WHERE {where} ORDER BY label LIMIT %(limit)s"  # noqa: S608
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        return cast(list[dict[str, Any]], await cur.fetchall())  # dict_row factory


async def get_item(pool: AsyncConnectionPool, kind: str, item_id: str) -> dict[str, Any] | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, label, parent_id, attrs, active FROM master_data WHERE kind = %s AND id = %s", (kind, item_id)
        )
        return cast(dict[str, Any] | None, await cur.fetchone())


async def save_submission(pool: AsyncConnectionPool, reference: str, form: str, release: str, payload: dict) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO submissions (reference, form, release, payload) VALUES (%s, %s, %s, %s)",
            (reference, form, release, Jsonb(payload)),
        )


async def list_submissions(pool: AsyncConnectionPool, form: str | None, limit: int) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        if form:
            cur = await conn.execute(
                "SELECT reference, form, release, payload, created_at FROM submissions WHERE form = %s "
                "ORDER BY id DESC LIMIT %s",
                (form, limit),
            )
        else:
            cur = await conn.execute(
                "SELECT reference, form, release, payload, created_at FROM submissions ORDER BY id DESC LIMIT %s",
                (limit,),
            )
        return cast(list[dict[str, Any]], await cur.fetchall())  # dict_row factory
