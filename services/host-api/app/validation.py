"""Host business validation. This is the existing application's own code: it knows its forms.
The assistant never imports or mirrors it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

Lookup = Callable[[str, str], Awaitable[dict[str, Any] | None]]
Errors = dict[str, str]
CENT = Decimal("0.01")


def _text(payload: dict, key: str, errors: Errors, *, required: bool, max_len: int) -> None:
    value = payload.get(key)
    if value in (None, ""):
        if required:
            errors[key] = "Required."
        return
    if not isinstance(value, str) or len(value) > max_len:
        errors[key] = f"Must be text of at most {max_len} characters."


def _int(payload: dict, key: str, errors: Errors, lo: int, hi: int, *, required: bool = True) -> None:
    value = payload.get(key)
    if value in (None, ""):
        if required:
            errors[key] = "Required."
        return
    try:
        number = int(str(value))
    except ValueError:
        errors[key] = "Must be a whole number."
        return
    if not lo <= number <= hi:
        errors[key] = f"Must be between {lo} and {hi}."


def _choice(payload: dict, key: str, allowed: set[str], errors: Errors, *, required: bool = True) -> None:
    value = payload.get(key)
    if value in (None, ""):
        if required:
            errors[key] = "Required."
    elif value not in allowed:
        errors[key] = "Not an allowed option."


def decimal_of(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


async def _ref(
    lookup: Lookup,
    payload: dict,
    key: str,
    kind: str,
    errors: Errors,
    *,
    parent: str | None = None,
    parent_key: str | None = None,
    required: bool = True,
) -> None:
    value = payload.get(key)
    if value in (None, ""):
        if required:
            errors[key] = "Required."
        return
    item = await lookup(kind, str(value))
    if item is None or not item["active"]:
        errors[key] = "Unknown or inactive selection."
    elif parent_key is not None and item["parent_id"] != parent:
        errors[key] = f"Does not belong to the selected {parent_key.replace('_', ' ')}."


async def validate_tender_overview(payload: dict, release: str, lookup: Lookup) -> Errors:
    errors: Errors = {}
    await _ref(lookup, payload, "tender_reference", "tenders", errors)
    title_key = "project_description" if release == "B" else "project_title"
    _text(payload, title_key, errors, required=True, max_len=120)
    await _ref(lookup, payload, "bidder_organization", "organizations", errors)
    _choice(payload, "procurement_mode", {"open", "limited", "single_source"}, errors)
    _choice(payload, "work_category", {"civil", "mechanical", "electrical"}, errors)
    await _ref(lookup, payload, "state", "states", errors)
    await _ref(lookup, payload, "district", "districts", errors, parent=payload.get("state"), parent_key="state")
    await _ref(lookup, payload, "office", "offices", errors, parent=payload.get("district"), parent_key="district")
    deadline = payload.get("deadline")
    try:
        if not deadline:
            errors["deadline"] = "Required."
        elif date.fromisoformat(str(deadline)) <= date.today():
            errors["deadline"] = "The deadline must be a future date."
    except ValueError:
        errors["deadline"] = "Must be a date."
    _int(payload, "delivery_days", errors, 1, 365)
    budget = payload.get("estimated_budget")
    if budget not in (None, ""):
        amount = decimal_of(budget)
        if amount is None or amount < 0 or amount != amount.quantize(CENT):
            errors["estimated_budget"] = "Must be a non-negative amount with at most 2 decimals."
    _choice(payload, "joint_venture", {"yes", "no"}, errors)
    if payload.get("joint_venture") == "yes":
        await _ref(lookup, payload, "partner_organization", "organizations", errors)
        _int(payload, "partner_share", errors, 1, 99)
    if release == "B":
        _choice(payload, "funding_source", {"state_budget", "central_grant", "world_bank"}, errors)
    else:
        _text(payload, "notes", errors, required=False, max_len=500)
    return errors


async def validate_technical_bid(payload: dict, release: str, lookup: Lookup) -> Errors:
    errors: Errors = {}
    await _ref(lookup, payload, "tender", "tenders", errors)
    await _ref(lookup, payload, "package", "packages", errors, parent=payload.get("tender"), parent_key="tender")
    await _ref(lookup, payload, "technical_lead", "employees", errors)
    _choice(payload, "equipment_category", {"pump", "motor", "panel"}, errors)
    await _ref(
        lookup,
        payload,
        "manufacturer",
        "vendors",
        errors,
        parent=payload.get("equipment_category"),
        parent_key="equipment_category",
    )
    await _ref(
        lookup, payload, "model", "models", errors, parent=payload.get("manufacturer"), parent_key="manufacturer"
    )
    standards = payload.get("standards") or []
    if not isinstance(standards, list) or not standards:
        errors["standards"] = "Choose at least one standard."
    else:
        for standard in standards:
            if await lookup("standards", str(standard)) is None:
                errors["standards"] = "Unknown standard."
    _choice(payload, "compliance_status", {"compliant", "deviation", "na"}, errors)
    if payload.get("compliance_status") == "deviation":
        _text(payload, "deviation_reason", errors, required=True, max_len=500)
    _int(payload, "lead_time_weeks", errors, 1, 52)
    _int(payload, "warranty_months", errors, 0, 120)
    rows = payload.get("equipment") or []
    if not rows:
        errors["equipment"] = "Add at least one equipment row."
    for index, row in enumerate(rows):
        row_errors: Errors = {}
        await _ref(lookup, row, "item", "catalog", row_errors)
        _int(row, "quantity", row_errors, 1, 10000)
        await _ref(lookup, row, "uom", "uoms", row_errors)
        _text(row, "remarks", row_errors, required=False, max_len=200)
        for key, message in row_errors.items():
            errors[f"equipment[{index}].{key}"] = message
    for index, row in enumerate(payload.get("requirements") or []):
        if row.get("response") not in (None, "", "complies", "partial", "not_complies"):
            errors[f"requirements[{index}].response"] = "Not an allowed response."
    if payload.get("attestation") is not True:
        errors["attestation"] = "The declaration must be confirmed by the bidder."
    return errors


async def commercial_totals(payload: dict, lookup: Lookup) -> tuple[Errors, dict[str, str]]:
    """Recomputes every line with Decimal. Client totals are checked, never trusted."""
    errors: Errors = {}
    taxable = tax = Decimal(0)
    for index, line in enumerate(payload.get("lines") or []):
        quantity, rate = decimal_of(line.get("quantity")), decimal_of(line.get("rate"))
        code = await lookup("tax_codes", str(line.get("tax_code") or ""))
        if quantity is None or quantity <= 0:
            errors[f"lines[{index}].quantity"] = "Must be a positive number."
            continue
        if rate is None or rate < 0:
            errors[f"lines[{index}].rate"] = "Must be a non-negative amount."
            continue
        if code is None or code["parent_id"] != payload.get("tax_region"):
            errors[f"lines[{index}].tax_code"] = "Choose a tax code for the selected tax region."
            continue
        amount = (quantity * rate).quantize(CENT, ROUND_HALF_UP)
        taxable += amount
        tax += (amount * Decimal(code["attrs"]["rate"])).quantize(CENT, ROUND_HALF_UP)
    discount = Decimal(0)
    kind, rate_value = payload.get("discount_type"), decimal_of(payload.get("discount_rate"))
    if kind == "percent" and rate_value is not None:
        discount = (taxable * rate_value / 100).quantize(CENT, ROUND_HALF_UP)
    elif kind == "flat" and rate_value is not None:
        discount = rate_value.quantize(CENT, ROUND_HALF_UP)
    total = taxable - discount + tax
    return errors, {
        "taxable": f"{taxable:.2f}",
        "discount": f"{discount:.2f}",
        "tax": f"{tax:.2f}",
        "grand_total": f"{total:.2f}",
    }


async def validate_commercial_bid(payload: dict, release: str, lookup: Lookup) -> Errors:
    errors: Errors = {}
    await _ref(lookup, payload, "tender", "tenders", errors)
    await _ref(lookup, payload, "supplier", "suppliers", errors)
    _choice(payload, "currency", {"INR", "USD", "EUR"}, errors)
    _choice(payload, "payment_terms", {"30", "40", "60"} if release == "B" else {"30", "45", "60"}, errors)
    await _ref(lookup, payload, "tax_region", "tax_regions", errors)
    _choice(payload, "discount_type", {"none", "percent", "flat"}, errors)
    if payload.get("discount_type") in ("percent", "flat"):
        rate = decimal_of(payload.get("discount_rate"))
        upper = Decimal(50) if payload["discount_type"] == "percent" else Decimal(10_000_000)
        if rate is None or not Decimal(0) <= rate <= upper:
            errors["discount_rate"] = f"Must be between 0 and {upper}."
    lines = payload.get("lines") or []
    if not lines:
        errors["lines"] = "Add at least one BOQ line."
    for index, line in enumerate(lines):
        line_errors: Errors = {}
        await _ref(lookup, line, "item", "catalog", line_errors)
        await _ref(lookup, line, "uom", "uoms", line_errors)
        for key, message in line_errors.items():
            errors[f"lines[{index}].{key}"] = message
    _choice(payload, "shipping_mode", {"road", "rail", "sea", "air"}, errors)
    await _ref(lookup, payload, "delivery_location", "addresses", errors)
    total_errors, totals = await commercial_totals(payload, lookup)
    errors.update(total_errors)
    if not total_errors and payload.get("totals") != totals:
        errors["totals"] = "Totals do not match the server's calculation. Reload and try again."
    return errors


VALIDATORS: dict[str, Callable[[dict, str, Lookup], Awaitable[Errors]]] = {
    "tender-overview": validate_tender_overview,
    "technical-bid": validate_technical_bid,
    "commercial-bid": validate_commercial_bid,
}
