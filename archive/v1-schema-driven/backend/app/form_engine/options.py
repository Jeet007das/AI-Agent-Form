"""Trusted option providers. Option values always come from here; the LLM never supplies option ids."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from app.form_engine.schema import ColumnDefinition, FieldDefinition, Option


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9@.]+", " ", text.lower()).strip()


class DirectoryEntry(BaseModel):
    value: str
    label: str
    email: str | None = None


class OptionProvider(Protocol):
    def get(self, value: str) -> Option | None: ...

    def search(self, query: str, limit: int = 10) -> list[Option]: ...

    def resolve_text(self, text: str) -> list[Option]: ...


class StaticOptionProvider:
    """Options from a fixed list (inline schema options or a directory file)."""

    def __init__(self, entries: list[DirectoryEntry]) -> None:
        self._entries = entries
        self._by_value = {e.value: e for e in entries}

    @classmethod
    def from_options(cls, options: list[Option]) -> StaticOptionProvider:
        return cls([DirectoryEntry(value=o.value, label=o.label) for o in options])

    def _option(self, entry: DirectoryEntry) -> Option:
        return Option(value=entry.value, label=entry.label)

    def get(self, value: str) -> Option | None:
        entry = self._by_value.get(value)
        return self._option(entry) if entry else None

    def search(self, query: str, limit: int = 10) -> list[Option]:
        q = normalize(query)
        if not q:
            return [self._option(e) for e in self._entries[:limit]]
        hits = [
            e
            for e in self._entries
            if q in normalize(e.label) or q in normalize(e.value) or (e.email and q in e.email.lower())
        ]
        return [self._option(e) for e in hits[:limit]]

    def resolve_text(self, text: str) -> list[Option]:
        """Map free text to options: exact value/label/email first, then entries containing every word."""
        q = normalize(text)
        if not q:
            return []
        exact = [e for e in self._entries if q in (normalize(e.value), normalize(e.label), (e.email or "").lower())]
        if exact:
            return [self._option(e) for e in exact]
        words = q.split()
        partial = [e for e in self._entries if all(w in normalize(e.label).split() for w in words)]
        if not partial:
            partial = [e for e in self._entries if all(w in normalize(e.label) for w in words)]
        return [self._option(e) for e in partial]


class OptionRegistry:
    def __init__(self, sources: dict[str, StaticOptionProvider]) -> None:
        self._sources = sources

    @classmethod
    def load(cls, contracts_dir: Path) -> OptionRegistry:
        sources: dict[str, StaticOptionProvider] = {}
        for path in sorted((contracts_dir / "options").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            entries = [DirectoryEntry.model_validate(o) for o in data["options"]]
            sources[data["source"]] = StaticOptionProvider(entries)
        return cls(sources)

    def for_field(self, field: FieldDefinition | ColumnDefinition) -> OptionProvider | None:
        if isinstance(field, FieldDefinition) and field.option_source:
            return self._sources.get(field.option_source)
        if field.options:
            return StaticOptionProvider.from_options(field.options)
        return None
