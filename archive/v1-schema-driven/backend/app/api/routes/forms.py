"""Form schema and trusted option lookups (for example the owner autocomplete)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import AppServices, get_services
from app.api.schemas import ErrorEnvelope
from app.core.errors import AppError, ErrorCode
from app.core.security import Identity, get_identity
from app.form_engine.schema import FormSchema, Option

router = APIRouter(prefix="/api/v1/forms", tags=["forms"])
_ERRORS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorEnvelope} for code in (401, 404, 422)}


@router.get("/{form_id}/schema", response_model=FormSchema, responses=_ERRORS)
async def get_schema(
    form_id: str,
    version: str | None = Query(default=None, pattern=r"^\d+\.\d+$"),
    _: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> FormSchema:
    return svc.forms.get(form_id, version) if version else svc.forms.latest(form_id)


@router.get("/{form_id}/options/{field_id}", response_model=list[Option], responses=_ERRORS)
async def search_options(
    form_id: str,
    field_id: str,
    q: str = Query(default="", max_length=100),
    value: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=10, ge=1, le=50),
    _: Identity = Depends(get_identity),
    svc: AppServices = Depends(get_services),
) -> list[Option]:
    """Search a field's trusted options, or look up one option by `value`."""
    schema = svc.forms.latest(form_id)
    field = schema.field(field_id)
    provider = svc.options.for_field(field) if field else None
    if provider is None:
        raise AppError(ErrorCode.NOT_FOUND, "That field has no options.", status_code=404)
    if value is not None:
        option = provider.get(value)
        return [option] if option else []
    return provider.search(q, limit)
