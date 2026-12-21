"""Loads trusted form definitions from `contracts/forms`."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.errors import AppError, ErrorCode
from app.form_engine.schema import FormSchema


class FormRegistry:
    def __init__(self, forms: list[FormSchema]) -> None:
        self._forms = {(f.form_id, f.version): f for f in forms}
        self._latest: dict[str, FormSchema] = {}
        for form in forms:
            current = self._latest.get(form.form_id)
            if current is None or _version_key(form.version) > _version_key(current.version):
                self._latest[form.form_id] = form

    @classmethod
    def load(cls, contracts_dir: Path) -> FormRegistry:
        forms = [
            FormSchema.model_validate(json.loads(p.read_text(encoding="utf-8")))
            for p in sorted((contracts_dir / "forms").glob("*.json"))
        ]
        return cls(forms)

    def all(self) -> list[FormSchema]:
        return list(self._forms.values())

    def latest(self, form_id: str) -> FormSchema:
        form = self._latest.get(form_id)
        if form is None:
            raise AppError(ErrorCode.FORM_NOT_FOUND, "That form does not exist.", status_code=404)
        return form

    def get(self, form_id: str, version: str) -> FormSchema:
        form = self._forms.get((form_id, version))
        if form is None:
            raise AppError(ErrorCode.FORM_NOT_FOUND, "That form version does not exist.", status_code=404)
        return form


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))
