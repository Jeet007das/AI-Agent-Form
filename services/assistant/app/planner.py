"""Deterministic policy and planning. Given the user's facts and the live snapshot it decides the next small
batch of typed actions, or one focused question, or the review hand-off. It never invents ids or values:
every option id comes from the current snapshot or from search results the widget actually returned."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.contracts import (
    AddRow,
    ChooseResult,
    FieldDescriptor,
    OptionDesc,
    Question,
    Search,
    SelectMany,
    SelectOption,
    SetValue,
    Snapshot,
    Summary,
)
from app.matching import (
    grounded,
    human,
    is_empty,
    label_score,
    match_options,
    norm,
    parse_bool,
    parse_dates,
    parse_number,
    restore_ambiguity,
    same_value,
    stated,
    unit_conflict,
    within,
)

PARENT_KINDS = {"select", "radio", "combobox"}
MAX_FACTS = 60

REPLACE, KEEP, USE, SKIP = "replace", "keep", "use", "skip"


@dataclass
class Fact:
    id: str
    target: str
    user_term: str
    value: str
    evidence: str
    turn_id: str
    source: str = ""  # the user's whole message, so their own words can ground the field
    correction: bool = False
    grid: str = ""
    new_row: int = 0
    row_number: int = 0
    row_key: str | None = None
    status: str = "pending"  # pending | searched | applied | unchanged | asked | failed | skipped
    note: str = ""
    shown: str = ""
    label: str = ""
    results: list[OptionDesc] | None = None
    chosen: str | None = None
    confirmed_label: str | None = None
    confirmed_replace: bool = False
    tries: int = 0
    hint: OptionDesc | None = None  # a unique candidate from the optional lookup provider; verified by the widget
    hint_tried: bool = False

    @property
    def active(self) -> bool:
        return self.status in ("pending", "searched")


@dataclass
class RowRequest:
    id: str
    grid: str
    count: int
    turn_id: str
    added: int = 0
    keys: list[str] = field(default_factory=list)
    status: str = "pending"  # pending | done | refused


@dataclass
class PendingQuestion:
    question: Question
    fact_id: str | None
    choices: dict[str, str]  # option id -> meaning (option id for picks, or REPLACE/KEEP/USE/SKIP)


@dataclass
class Plan:
    actions: list[Any]
    status: str
    message: str
    question: Question | None
    summary: Summary


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


# ---------------------------------------------------------------- field resolution
def resolve(fact: Fact, snapshot: Snapshot) -> tuple[FieldDescriptor | None, list[FieldDescriptor]]:
    """Best matching live field for a fact, plus close alternatives (for questions)."""
    target = fact.confirmed_label or fact.target
    candidates = snapshot.fields
    in_grid = [f for f in candidates if fact.grid and f.row and label_score(fact.grid, f.row.grid) >= 0.6]
    grid = next((g for g in snapshot.grids if fact.grid and label_score(fact.grid, g.label) >= 0.6), None)
    columns = (grid.columns if grid else []) + [f.label for f in in_grid]
    # A model may tag a header field (e.g. "Tax region") with a grid; only real column names stay in the grid.
    if fact.grid and any(label_score(target, c) >= 0.6 for c in columns):
        if fact.row_key:
            candidates = [f for f in in_grid if f.row and f.row.key == fact.row_key]
        elif fact.row_number:
            candidates = [f for f in in_grid if f.row and f.row.index == fact.row_number]
        elif fact.new_row:
            return None, []  # waits for the requested row to be added
        else:
            candidates = in_grid
    else:
        candidates = [f for f in candidates if f.row is None] or candidates
    scored = sorted(((label_score(target, f.label), f) for f in candidates), key=lambda x: -x[0])
    if not scored or scored[0][0] < 0.6:
        close = [f for s, f in scored if s > 0.15][:3]
        return None, close
    best = scored[0][0]
    ties = [f for s, f in scored if best - s < 0.02]
    if len(ties) > 1 and fact.confirmed_label is None:
        return None, ties
    return scored[0][1], []


# ---------------------------------------------------------------- planning
@dataclass
class _Draft:
    actions: list[Any] = field(default_factory=list)
    question: PendingQuestion | None = None
    question_rank: int = 99
    stop: bool = False

    def ask(self, rank: int, pending: PendingQuestion) -> None:
        if rank < self.question_rank:
            self.question, self.question_rank = pending, rank


def _confirm_replace(fact: Fact, f: FieldDescriptor, new_text: str) -> PendingQuestion:
    current = f.value_label or (", ".join(f.value) if isinstance(f.value, list) else str(f.value))
    q = Question(
        question_id=new_id("q"),
        kind="confirm_replace",
        field_label=human(f),
        options=[
            OptionDesc(id=REPLACE, label=f"Replace with “{new_text}”"),
            OptionDesc(id=KEEP, label=f"Keep “{current}”"),
        ],
    )
    return PendingQuestion(q, fact.id, {REPLACE: REPLACE, KEEP: KEEP})


def _needs_replace_confirmation(fact: Fact, f: FieldDescriptor) -> bool:
    has_value = not is_empty(f.value) and not (f.kind == "checkbox" and f.value is False)
    return has_value and not (fact.correction or fact.confirmed_replace)


def _plan_fact(fact: Fact, f: FieldDescriptor, today: date, draft: _Draft) -> None:
    fact.label = human(f)
    if f.read_only:
        fact.status, fact.note = "failed", "calculated by the form; it can't be typed in"
        return

    def act(action: Any, shown: str) -> None:
        fact.shown = shown
        draft.actions.append(action)

    if f.kind == "combobox":
        if fact.chosen:
            act(ChooseResult(id=new_id("a"), ref=f.ref, option_id=fact.chosen), fact.shown or fact.value)
            return
        if fact.results is None:
            already = f.value_label and fact.value and norm(f.value_label).startswith(norm(fact.value))
            if already or (fact.hint and f.value == fact.hint.id):
                fact.status, fact.shown = "unchanged", f.value_label or fact.value
                return
            if _needs_replace_confirmation(fact, f):
                draft.ask(2, _confirm_replace(fact, f, fact.value))
                return
            # A unique lookup candidate sharpens the search; the widget's own results still decide.
            query = (fact.hint.label if fact.hint else fact.value).strip()[:80]
            min_query = (f.constraints.min_query if f.constraints else None) or 2
            if len(query) < min_query:
                fact.status, fact.note = "failed", f"needs at least {min_query} characters to search"
                return
            act(Search(id=new_id("a"), ref=f.ref, query=query), query)
            return
        exact = [o for o in fact.results if norm(o.label) == norm(fact.value)]
        verified = [o for o in fact.results if fact.hint and o.id == fact.hint.id]
        picks = verified or (exact if len(exact) == 1 else fact.results)
        if len(picks) == 1:
            act(ChooseResult(id=new_id("a"), ref=f.ref, option_id=picks[0].id), picks[0].label)
        elif not picks and fact.hint is not None:
            # The widget did not confirm the lookup's candidate: search again with the person's own words.
            fact.hint, fact.results = None, None
            act(Search(id=new_id("a"), ref=f.ref, query=fact.value.strip()[:80]), fact.value)
        elif not picks:
            fact.status, fact.note = "failed", f"no match for “{fact.value}”"
        else:
            q = Question(question_id=new_id("q"), kind="choose_option", field_label=human(f), options=picks[:8])
            draft.ask(1, PendingQuestion(q, fact.id, {o.id: o.id for o in picks[:8]}))
        return

    if f.kind in ("select", "radio"):
        options = f.options or []
        if fact.chosen:
            matches = [o for o in options if o.id == fact.chosen]
        else:
            matches = match_options(fact.value, options)
        if not options:
            return  # options still loading; wait
        if len(matches) == 1:
            option = matches[0]
            if f.value == option.id:
                fact.status, fact.shown = "unchanged", option.label
            elif _needs_replace_confirmation(fact, f):
                draft.ask(2, _confirm_replace(fact, f, option.label))
            else:
                act(SelectOption(id=new_id("a"), ref=f.ref, option_id=option.id), option.label)
            return
        shown = (matches or options)[:10]
        q = Question(question_id=new_id("q"), kind="choose_option", field_label=human(f), options=shown)
        draft.ask(1, PendingQuestion(q, fact.id, {o.id: o.id for o in shown}))
        return

    if f.kind == "multiselect":
        options = f.options or []
        parts = [p for p in re.split(r",|;|\band\b", fact.value) if p.strip()]
        ids: list[str] = []
        for part in parts:
            matches = match_options(part, options)
            if len(matches) != 1:
                shown = (matches or options)[:10]
                q = Question(question_id=new_id("q"), kind="choose_option", field_label=human(f), options=shown)
                fact.note = f"“{part.strip()}” is not one clear option"
                draft.ask(3, PendingQuestion(q, fact.id, {o.id: o.id for o in shown}))
                return
            ids.append(matches[0].id)
        current = list(f.value) if isinstance(f.value, list) else []
        wanted = ids if fact.correction else sorted(set(current) | set(ids))
        labels = ", ".join(o.label for o in options if o.id in wanted)
        if same_value(f, wanted):
            fact.status, fact.shown = "unchanged", labels
        else:
            act(SelectMany(id=new_id("a"), ref=f.ref, option_ids=wanted), labels)
        return

    if f.kind == "checkbox":
        flag = parse_bool(fact.value)
        if flag is None:
            fact.status, fact.note = "failed", "needs a yes or no"
        elif f.value == flag:
            fact.status, fact.shown = "unchanged", "Yes" if flag else "No"
        else:
            act(SetValue(id=new_id("a"), ref=f.ref, value=flag), "Yes" if flag else "No")
        return

    # Free-entry fields: the user's own words must name this field (catches renamed labels).
    # Grid cells are grounded by their row and column; renamed-label checks matter for top-level fields.
    if (
        not fact.confirmed_label
        and not f.row
        and not grounded(f"{fact.user_term} {fact.evidence} {fact.source}", f.label)
    ):
        q = Question(
            question_id=new_id("q"),
            kind="confirm_target",
            field_label=f.label,
            options=[OptionDesc(id=USE, label=f"Yes, put it in “{f.label}”"), OptionDesc(id=SKIP, label="No, skip it")],
        )
        draft.ask(4, PendingQuestion(q, fact.id, {USE: f.label, SKIP: SKIP}))
        fact.note = f"you said “{fact.user_term or fact.value}”; the closest field is “{f.label}”"
        return

    if f.kind == "number":
        units = unit_conflict(fact.value, f.label)
        if units:
            fact.status = "failed"
            given, unit = units
            fact.note = f"“{fact.value}” is in {given}, but this field takes {unit}: tell me the value in {unit}"
            return
        number = parse_number(fact.value)
        problem = "is not a number" if number is None else within(number, f)
        if number is None or problem:
            fact.status, fact.note = "failed", f"“{fact.value}” {problem}"
            return
        new_value: str = number
    elif f.kind == "date":
        readings = restore_ambiguity(parse_dates(fact.value, today), f"{fact.evidence} {fact.source}", today)
        if not readings:
            fact.status, fact.note = "failed", f"“{fact.value}” is not a date I can read"
            return
        if len(readings) > 1 and not fact.chosen:
            opts = [OptionDesc(id=d.isoformat(), label=f"{d.day} {d:%B %Y}") for d in readings]
            q = Question(question_id=new_id("q"), kind="choose_option", field_label=human(f), options=opts)
            draft.ask(1, PendingQuestion(q, fact.id, {o.id: o.id for o in opts}))
            return
        new_value = fact.chosen or readings[0].isoformat()
    else:
        new_value = fact.value.strip()
        limit = f.constraints.max_length if f.constraints else None
        if limit and len(new_value) > limit:
            fact.status, fact.note = "failed", f"is longer than {limit} characters"
            return
    if same_value(f, new_value):
        fact.status, fact.shown = "unchanged", new_value
    elif _needs_replace_confirmation(fact, f):
        draft.ask(2, _confirm_replace(fact, f, new_value))
    else:
        act(SetValue(id=new_id("a"), ref=f.ref, value=new_value), new_value)


def plan(
    facts: list[Fact],
    rows: list[RowRequest],
    snapshot: Snapshot,
    today: date,
    turn_id: str,
    action_index: dict[str, tuple[str, str]],
    extra_note: str = "",
) -> tuple[Plan, PendingQuestion | None]:
    draft = _Draft()

    # 1. Explicitly requested rows first, one at a time, through the host's own callback.
    for request in rows:
        if request.status != "pending":
            continue
        grid = next((g for g in snapshot.grids if label_score(request.grid, g.label) >= 0.6), None)
        if grid is None or not grid.can_add_row:
            request.status = "refused"
            continue
        action = AddRow(id=new_id("a"), grid_ref=grid.ref)
        action_index[action.id] = (request.id, "add_row")
        return _finish(facts, rows, snapshot, turn_id, [action], None, extra_note), None

    # 2. Facts in the on-screen order of their target fields, so parents (State) come before children (District).
    position = {f.ref: i for i, f in enumerate(snapshot.fields)}
    resolved = [(fact, *resolve(fact, snapshot)) for fact in facts if fact.active]
    # Values the person's own message does not carry are model inventions: dropped silently, never asked about.
    for fact, target, _ in resolved:
        if fact.chosen or fact.confirmed_label or not fact.source:
            continue
        kind = target.kind if target else "text"
        label = target.label if target else fact.target
        best = match_options(fact.value, target.options or []) if target and target.options else []
        if not stated(fact.value, fact.source, kind, label, best[0].label if best else ""):
            fact.status, fact.note = "skipped", "not stated in the message"
    resolved = [(fact, t, alts) for fact, t, alts in resolved if fact.active]
    ready = sorted(
        ((fact, t) for fact, t, _ in resolved if t is not None and t.enabled), key=lambda p: position[p[1].ref]
    )
    waiting = [(fact, t, alts) for fact, t, alts in resolved if t is None or not t.enabled]
    for fact, target in ready:
        before = len(draft.actions)
        _plan_fact(fact, target, today, draft)
        if len(draft.actions) > before:
            action = draft.actions[-1]
            action_index[action.id] = (fact.id, action.op)
            # A choice may enable, reload or reveal other fields: apply it, then re-read the form before going on.
            if action.op in ("select_option", "choose_result") and target.kind in PARENT_KINDS and waiting:
                break
    if draft.actions:
        return _finish(facts, rows, snapshot, turn_id, draft.actions, None, extra_note), None

    # 3. Nothing left to apply: explain what is blocked or unknown, one question at a time.
    for fact, disabled_target, alternatives in waiting:
        if disabled_target is not None:
            # Kept for the next message: it is retried as soon as the choice it depends on is made.
            fact.status, fact.note, fact.label = "blocked", "waits for the choice it depends on", human(disabled_target)
            continue
        if fact.new_row:
            fact.status, fact.note = "failed", "the row was not added"
            continue
        usable = [f for f in alternatives[:3] if f.enabled]
        options = [OptionDesc(id=f"use:{f.ref}", label=f"Use “{f.label}”") for f in usable]
        options.append(OptionDesc(id=SKIP, label="Skip it"))
        q = Question(question_id=new_id("q"), kind="unmatched", field_label=fact.target, options=options)
        fact.label = fact.target
        draft.ask(5, PendingQuestion(q, fact.id, {**{f"use:{f.ref}": f.label for f in usable}, SKIP: SKIP}))
        fact.status, fact.note = "asked", "no field with that name on this form"
    pending = draft.question
    if pending and pending.fact_id:
        for fact in facts:
            if fact.id == pending.fact_id and fact.status in ("pending", "searched"):
                fact.status = "asked"
    return _finish(facts, rows, snapshot, turn_id, [], pending, extra_note), pending


def _question_text(pending: PendingQuestion, facts: list[Fact]) -> str:
    q = pending.question
    fact = next((f for f in facts if f.id == pending.fact_id), None)
    value = fact.value if fact else ""
    if q.kind == "choose_option":
        if fact and fact.results is not None:
            return f"I found several matches for “{value}” in {q.field_label}. Which one is it?"
        return f"Which {q.field_label} did you mean" + (f" by “{value}”?" if value else "?")
    if q.kind == "confirm_replace":
        return f"{q.field_label} already has a value. Should I replace it?"
    if q.kind == "confirm_target":
        named = fact.user_term if fact and fact.user_term else ""
        lead = f"This form has no field called “{named}”. " if named else "You didn't name a field for this value. "
        return f"{lead}Should “{value}” go into {q.field_label}?"
    return f"I couldn't find a field for “{q.field_label}” on this form. Which field did you mean?"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _finish(
    facts: list[Fact],
    rows: list[RowRequest],
    snapshot: Snapshot,
    turn_id: str,
    actions: list[Any],
    pending: PendingQuestion | None,
    extra_note: str,
) -> Plan:
    applied = [
        {"label": f.label or f.target, "value": f.shown}
        for f in facts
        if f.turn_id == turn_id and f.status == "applied"
    ]
    failed = [
        {"label": f.label or f.target, "reason": f.note} for f in facts if f.turn_id == turn_id and f.status == "failed"
    ]
    failed += [
        {"label": r.grid, "reason": "the form did not add the row"}
        for r in rows
        if r.turn_id == turn_id and r.status == "refused"
    ]
    asked = {f.label for f in facts if f.status == "asked"}
    missing = [
        human(f)
        for f in snapshot.fields
        if f.required
        and (is_empty(f.value) or (f.kind == "checkbox" and f.value is not True))
        and human(f) not in asked
    ]
    summary = Summary(
        applied=applied,
        failed=failed,
        missing_required=missing[:12],
        pending=[f.label or f.target for f in facts if f.active or f.status == "blocked"],
    )
    blocked = [f.label or f.target for f in facts if f.status == "blocked"]
    if actions:
        return Plan(actions, "action", "", None, summary)
    parts: list[str] = []
    if applied:
        parts.append(f"I filled in {_join(list(dict.fromkeys(a['label'] for a in applied)))}.")
    if pending:
        parts.append(_question_text(pending, facts))
        status = "clarify"
    elif missing:
        group = missing[:4]
        more = f" (and {len(missing) - 4} more)" if len(missing) > 4 else ""
        parts.append(f"Still needed: {_join(group)}{more}. Tell me these and I'll fill them in.")
        status = "clarify"
    else:
        parts.append(
            "All fields marked as required now have a value. Please review the form and press its Submit "
            "button yourself; the form will run its own checks."
        )
        status = "review"
    if blocked:
        parts.append(f"I'll fill {_join(blocked)} once the choice it depends on is made.")
    if snapshot.manual_only:
        items = _join([f"“{label}”" for label in snapshot.manual_only[:3]])
        parts.append(f"These are yours to complete by hand: {items}.")
    if extra_note:
        parts.append(extra_note)
    message = re.sub(r"([?!])\.", r"\1", " ".join(parts))  # labels such as "Joint venture?" end in punctuation
    return Plan([], status, message, pending.question if pending else None, summary)


# ---------------------------------------------------------------- applying the user's answers and the browser's results
def answer(pending: PendingQuestion, option_id: str, facts: list[Fact]) -> None:
    fact = next((f for f in facts if f.id == pending.fact_id), None)
    meaning = pending.choices.get(option_id)
    if fact is None or meaning is None:
        return
    fact.status = "pending"
    fact.note = ""
    if meaning == SKIP or meaning == KEEP:
        fact.status = "skipped"
    elif meaning == REPLACE:
        fact.confirmed_replace = True
    elif pending.question.kind == "confirm_target":
        fact.confirmed_label = meaning
    elif pending.question.kind == "unmatched":
        fact.confirmed_label = meaning  # the label of the field the user picked
    else:
        fact.chosen = meaning
        chosen = next((o for o in pending.question.options if o.id == meaning), None)
        fact.shown = chosen.label if chosen else meaning


def text_answer(pending: PendingQuestion, message: str) -> str | None:
    """Maps a typed reply to one of the offered options, when it clearly picks one."""
    text = norm(message)
    if pending.question.kind in ("confirm_replace", "confirm_target"):
        yes = {"yes", "y", "replace", "use it", "yes please", "ok", "okay", "sure"}
        no = {"no", "n", "keep", "skip", "no thanks", "leave it"}
        if text in yes:
            return REPLACE if pending.question.kind == "confirm_replace" else USE
        if text in no:
            return KEEP if pending.question.kind == "confirm_replace" else SKIP
        return None
    hits = [o for o in pending.question.options if text and (norm(o.label) == text or norm(o.label).startswith(text))]
    return hits[0].id if len(hits) == 1 else None


def reconcile(
    facts: list[Fact],
    rows: list[RowRequest],
    results: list[Any],
    action_index: dict[str, tuple[str, str]],
    before: Snapshot,
    after: Snapshot,
) -> int:
    """Records what really happened in the browser. Returns how many actions came back stale."""
    stale = 0
    by_id = {f.id: f for f in facts}
    for result in results:
        owner, op = action_index.pop(result.action_id, (None, None))
        if owner is None:
            continue
        if op == "add_row":
            request = next((r for r in rows if r.id == owner), None)
            if request is None:
                continue
            if result.status == "applied":
                request.added += 1
                request.keys.extend(_new_row_keys(request.grid, before, after))
                if request.added >= request.count:
                    request.status = "done"
                    _bind_rows(facts, request)
            elif result.status == "stale":
                stale += 1
            else:
                request.status = "refused"
            continue
        fact = by_id.get(owner)
        if fact is None:
            continue
        if result.status == "stale":
            stale += 1
            fact.status = "pending"
            continue
        if op == "search":
            if result.status == "applied":
                fact.results = result.options or []
                fact.status = "searched"
            else:
                fact.status, fact.note = "failed", "the search did not work; you can try again"
            continue
        if result.status == "applied":
            fact.status = "applied"
            if result.observed and result.observed.value_label:
                fact.shown = result.observed.value_label
            continue
        fact.tries += 1
        if fact.tries < 2 and result.code in ("STALE_REF", "OPTION_NOT_AVAILABLE", "NOT_APPLIED"):
            fact.status = "pending"
            fact.results = None if op == "choose_result" else fact.results
        else:
            fact.status = "failed"
            fact.note = {
                "NOT_EDITABLE": "the field is not editable right now",
                "OPTION_NOT_AVAILABLE": "that option is no longer available",
                "NOT_APPLIED": "the form did not accept the value",
            }.get(result.code or "", "could not be filled")
    return stale


def _row_keys(grid: str, snapshot: Snapshot) -> list[str]:
    keys: list[str] = []
    for f in snapshot.fields:
        if f.row and label_score(grid, f.row.grid) >= 0.6 and f.row.key not in keys:
            keys.append(f.row.key)
    return keys


def _new_row_keys(grid: str, before: Snapshot, after: Snapshot) -> list[str]:
    old = set(_row_keys(grid, before))
    return [k for k in _row_keys(grid, after) if k not in old]


def _bind_rows(facts: list[Fact], request: RowRequest) -> None:
    for fact in facts:
        if fact.new_row and fact.row_key is None and label_score(fact.grid, request.grid) >= 0.6:
            if 1 <= fact.new_row <= len(request.keys):
                fact.row_key = request.keys[fact.new_row - 1]


def prune(facts: list[Fact]) -> list[Fact]:
    return facts[-MAX_FACTS:]


def explicit_row_request(message: str, grid: str) -> bool:
    """Rows are only added when the user plainly asks for it, never because the model thinks it helps."""
    # The person must say it ("add 12 units of P-200", "add a motor row"); a model's suggestion is never enough.
    return bool(re.search(r"\b(add|insert|append)\b", norm(message)))
