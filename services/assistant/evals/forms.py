"""Virtual browser forms for the evaluation suite.

A small simulator that behaves like the SDK in a host page: it renders field descriptors, applies the service's
typed actions with the host's own rules (cascades reset children, conditional fields appear and disappear, remote
search returns real catalogue rows) and reports what really happened. The forms resemble the demo fixtures but are
defined here independently, so the suite also exercises unseen labels and options. Nothing here is imported by the
service itself.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

Opt = tuple[str, str]

CATALOGS: dict[str, list[dict[str, str]]] = {
    "tenders": [
        {"id": "TND-2027-014", "label": "Water pump station upgrade, Barasat", "detail": "Open · closes Feb 2027"},
        {"id": "TND-2027-022", "label": "Rural road resurfacing, Nadia", "detail": "Open · closes Mar 2027"},
        {"id": "TND-2027-031", "label": "Water treatment plant expansion, Howrah", "detail": "Limited · Apr 2027"},
        {"id": "TND-2027-040", "label": "Substation upgrade, Cuttack", "detail": "Open · closes May 2027"},
    ],
    "organizations": [
        {"id": "ORG-101", "label": "Orion Engineering Pvt Ltd", "detail": "Kolkata · GSTIN 19AAACO1234F1Z5"},
        {"id": "ORG-102", "label": "Orion Engineering Works", "detail": "Pune · GSTIN 27AAFCO9876K1Z2"},
        {"id": "ORG-103", "label": "Delta Infra Projects", "detail": "Siliguri"},
        {"id": "ORG-104", "label": "Ganga Civil Contractors", "detail": "Durgapur"},
        {"id": "ORG-105", "label": "Kalinga Electricals", "detail": "Bhubaneswar"},
    ],
    "employees": [
        {"id": "EMP-201", "label": "Ananya Sen", "detail": "Mechanical lead"},
        {"id": "EMP-202", "label": "Rahul Verma", "detail": "Electrical lead"},
        {"id": "EMP-203", "label": "Ananya Iyer", "detail": "Civil lead"},
    ],
    "suppliers": [
        {"id": "SUP-301", "label": "Kirloskar Brothers Ltd", "detail": "Pune"},
        {"id": "SUP-302", "label": "Grundfos Pumps India", "detail": "Chennai"},
        {"id": "SUP-303", "label": "Crompton Greaves", "detail": "Mumbai"},
    ],
}


@dataclass
class Spec:
    label: str
    kind: str  # text | textarea | number | date | select | radio | multiselect | combobox
    required: bool | None = None
    options: list[Opt] | None = None
    catalog: str | None = None
    parent: str | None = None  # cascade: options depend on this field's value; reset when it changes
    by_parent: dict[str, list[Opt]] | None = None
    visible_if: tuple[str, str] | None = None  # conditional: rendered only when that field has that value
    constraints: dict[str, Any] | None = None
    read_only: bool = False
    initial: Any = None
    section: str | None = None


YES_NO = [("yes", "Yes"), ("no", "No")]
STATES = [("WB", "West Bengal"), ("OD", "Odisha"), ("MH", "Maharashtra"), ("KA", "Karnataka")]
DISTRICTS = {
    "WB": [("N24P", "North 24 Parganas"), ("S24P", "South 24 Parganas"), ("NAD", "Nadia"), ("HWH", "Howrah")],
    "OD": [("KHD", "Khordha"), ("CTC", "Cuttack")],
    "MH": [("PUN", "Pune"), ("MUM", "Mumbai Suburban")],
    "KA": [("BLR", "Bengaluru Urban"), ("MYS", "Mysuru")],
}
OFFICES = {
    "N24P": [("OFF-BRS", "Barasat Divisional Office"), ("OFF-BKP", "Barrackpore Sub-divisional Office")],
    "KHD": [("OFF-BBS", "Bhubaneswar Circle Office")],
}


def overview(release: str = "A") -> list[Spec]:
    specs = [
        Spec("Tender reference", "combobox", True, catalog="tenders", section="Tender"),
        Spec(
            "Project description" if release == "B" else "Project title",
            "textarea" if release == "B" else "text",
            True,
            constraints={"max_length": 120},
            section="Tender",
        ),
        Spec("Bidder organization", "combobox", True, catalog="organizations", section="Tender"),
        Spec(
            "Procurement mode",
            "select",
            True,
            options=[("open", "Open"), ("limited", "Limited"), ("single", "Single source")],
            section="Tender",
        ),
        Spec(
            "Work category",
            "select",
            True,
            options=[("civil", "Civil"), ("mechanical", "Mechanical"), ("electrical", "Electrical")],
            section="Tender",
        ),
        Spec("State", "select", True, options=STATES, section="Location"),
        Spec("District", "select", True, parent="State", by_parent=DISTRICTS, section="Location"),
        Spec("Office", "select", None, parent="District", by_parent=OFFICES, section="Location"),
        Spec("Deadline", "date", True, section="Schedule and budget"),
        Spec(
            "Delivery duration (days)",
            "number",
            True,
            constraints={"min": "1", "max": "365"},
            section="Schedule and budget",
        ),
        Spec(
            "Estimated budget (INR)",
            "number",
            None,
            constraints={"min": "0", "step": "0.01"},
            section="Schedule and budget",
        ),
        Spec("Currency", "text", None, read_only=True, initial="INR", section="Schedule and budget"),
        Spec("Joint venture?", "radio", True, options=YES_NO, section="Partners"),
        Spec(
            "Partner organization",
            "combobox",
            True,
            catalog="organizations",
            visible_if=("Joint venture?", "yes"),
            section="Partners",
        ),
        Spec(
            "Partner share (%)",
            "number",
            True,
            constraints={"min": "1", "max": "99"},
            visible_if=("Joint venture?", "yes"),
            section="Partners",
        ),
    ]
    if release == "B":
        specs.append(
            Spec(
                "Funding source",
                "select",
                True,
                options=[("state", "State budget"), ("central", "Central scheme"), ("loan", "Development bank loan")],
                section="Schedule and budget",
            )
        )
    else:
        specs.append(Spec("Notes", "textarea", None, constraints={"max_length": 500}, section="Partners"))
    return specs


def technical() -> list[Spec]:
    packages = {
        "TND-2027-014": [("PKG-A", "Package A: centrifugal pumps"), ("PKG-B", "Package B: motors and drives")],
        "TND-2027-031": [("PKG-C", "Package C: filtration units")],
    }
    return [
        Spec("Tender", "combobox", True, catalog="tenders"),
        Spec("Package", "select", True, parent="Tender", by_parent=packages),
        Spec("Technical lead", "combobox", True, catalog="employees"),
        Spec(
            "Equipment category",
            "select",
            True,
            options=[("pump", "Pump"), ("motor", "Motor"), ("panel", "Control panel")],
        ),
        Spec(
            "Standards",
            "multiselect",
            None,
            options=[
                ("IS1520", "IS 1520: horizontal centrifugal pumps"),
                ("ISO9906", "ISO 9906: pump acceptance tests"),
                ("IEC60034", "IEC 60034: rotating electrical machines"),
                ("IS325", "IS 325: three-phase induction motors"),
            ],
        ),
        Spec(
            "Compliance status",
            "select",
            True,
            options=[("compliant", "Compliant"), ("deviation", "Deviation"), ("na", "Not applicable")],
        ),
        Spec("Deviation reason", "textarea", True, visible_if=("Compliance status", "deviation")),
        Spec("Lead time (days)", "number", True, constraints={"min": "1", "max": "365"}),
        Spec("Warranty (months)", "number", True, constraints={"min": "0", "max": "120"}),
    ]


def commercial(release: str = "A") -> list[Spec]:
    middle = ("40", "40 days") if release == "B" else ("45", "45 days")
    return [
        Spec("Supplier", "combobox", True, catalog="suppliers"),
        Spec(
            "Currency",
            "select",
            True,
            options=[("INR", "INR – Indian rupee"), ("USD", "USD – US dollar"), ("EUR", "EUR – Euro")],
        ),
        Spec("Payment terms", "select", True, options=[("30", "30 days"), middle, ("60", "60 days")]),
        Spec("Tax region", "select", True, options=[("TR-WB", "West Bengal (intra-state)"), ("TR-IS", "Inter-state")]),
        Spec(
            "Tax code",
            "select",
            True,
            parent="Tax region",
            by_parent={
                "TR-WB": [("GST18", "GST18 (18%)"), ("GST12", "GST12 (12%)"), ("GST5", "GST5 (5%)")],
                "TR-IS": [("IGST18", "IGST18 (18%)"), ("IGST12", "IGST12 (12%)")],
            },
        ),
        Spec(
            "Discount type",
            "select",
            None,
            options=[("none", "No discount"), ("percent", "Percentage"), ("amount", "Fixed amount")],
        ),
        Spec(
            "Discount rate (%)",
            "number",
            True,
            constraints={"min": "0", "max": "50"},
            visible_if=("Discount type", "percent"),
        ),
        Spec("Shipping mode", "select", True, options=[("road", "Road"), ("rail", "Rail"), ("sea", "Sea")]),
    ]


FORMS = {
    "overview": ("Tender overview", lambda: overview("A")),
    "overview_b": ("Tender overview (release B)", lambda: overview("B")),
    "technical": ("Technical bid", technical),
    "commercial": ("Commercial bid", lambda: commercial("A")),
    "commercial_b": ("Commercial bid (release B)", lambda: commercial("B")),
}


class VirtualForm:
    def __init__(self, form: str, prefill: dict[str, Any] | None = None) -> None:
        self.form_label, make = FORMS[form]
        self.specs = {s.label: s for s in make()}
        self.refs = {label: f"f{i + 1}" for i, label in enumerate(self.specs)}
        self.by_ref = {ref: label for label, ref in self.refs.items()}
        self.values: dict[str, Any] = {label: s.initial for label, s in self.specs.items()}
        self.value_labels: dict[str, str | None] = {}
        self.results: dict[str, list[dict[str, str]]] = {}
        self.revision = 1
        self.invalid_actions: list[str] = []  # actions a correct planner never produces
        for label, value in (prefill or {}).items():
            self._store(label, value)
        self.initial = copy.deepcopy(self.values)

    # ------------------------------------------------------------------ host behaviour
    def options(self, spec: Spec) -> list[Opt]:
        if spec.by_parent is not None and spec.parent:
            return spec.by_parent.get(self.values.get(spec.parent) or "", [])
        return spec.options or []

    def visible(self, spec: Spec) -> bool:
        return spec.visible_if is None or self.values.get(spec.visible_if[0]) == spec.visible_if[1]

    def enabled(self, spec: Spec) -> bool:
        return spec.parent is None or bool(self.values.get(spec.parent))

    def _store(self, label: str, value: Any, value_label: str | None = None) -> None:
        spec = self.specs[label]
        changed = self.values.get(label) != value
        self.values[label] = value
        if value_label is None and spec.kind in ("select", "radio"):
            value_label = next((text for oid, text in self.options(spec) if oid == value), None)
        self.value_labels[label] = value_label
        if not changed:
            return
        for child in self.specs.values():
            if child.parent == label and self.values.get(child.label) is not None:
                self._store(child.label, None)  # cascade: the host resets and reloads children
            if child.visible_if and child.visible_if[0] == label and not self.visible(child):
                self._store(child.label, None)  # unmounted conditional field loses its value

    def descriptor(self, spec: Spec) -> dict[str, Any]:
        kind = spec.kind
        caps = {"combobox": ["search", "choose"], "select": ["select"], "radio": ["select"], "multiselect": ["select"]}
        out: dict[str, Any] = {
            "ref": self.refs[spec.label],
            "label": spec.label,
            "kind": kind,
            "confidence": "high",
            "value": self.values.get(spec.label),
            "value_label": self.value_labels.get(spec.label),
            "required": spec.required,
            "enabled": self.enabled(spec),
            "read_only": spec.read_only,
            "invalid": False,
            "capabilities": caps.get(kind, ["set"]),
        }
        if spec.section:
            out["section"] = spec.section
        if kind in ("select", "radio", "multiselect"):
            out["options"] = [{"id": oid, "label": text} for oid, text in self.options(spec)]
        if kind == "combobox":
            out["constraints"] = {"min_query": 2}
        elif spec.constraints:
            out["constraints"] = spec.constraints
        if kind == "multiselect" and out["value"] is None:
            out["value"] = []
        return out

    def snapshot(self) -> dict[str, Any]:
        return {
            "revision": f"r{self.revision}",
            "form_label": self.form_label,
            "fields": [self.descriptor(s) for s in self.specs.values() if self.visible(s)],
            "grids": [],
            "manual_only": [],
            "busy": False,
        }

    # ------------------------------------------------------------------ the SDK's executor, simulated
    def apply(self, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for action in actions:
            self.revision += 1
            results.append(self._apply(action))
        return results

    def _apply(self, action: dict[str, Any]) -> dict[str, Any]:
        aid, op = action["id"], action["op"]

        def fail(code: str, invalid: bool = False) -> dict[str, Any]:
            if invalid:
                self.invalid_actions.append(f"{op} {action.get('ref', action.get('grid_ref'))}: {code}")
            return {"action_id": aid, "status": "failed", "code": code}

        if op == "add_row":
            return fail("UNKNOWN_GRID", invalid=True)
        label = self.by_ref.get(action["ref"])
        spec = self.specs.get(label or "")
        if spec is None or not self.visible(spec):
            return fail("STALE_REF")
        if not self.enabled(spec) or spec.read_only:
            return fail("NOT_EDITABLE", invalid=spec.read_only)
        if op == "search":
            if spec.kind != "combobox":
                return fail("UNSUPPORTED", invalid=True)
            query = action["query"].lower()
            found = [dict(r) for r in CATALOGS[spec.catalog or ""] if query in r["label"].lower()][:10]
            self.results[spec.label] = found
            return {"action_id": aid, "status": "applied", "options": found}
        if op == "choose_result":
            option = next((o for o in self.results.get(spec.label, []) if o["id"] == action["option_id"]), None)
            if spec.kind != "combobox" or option is None:
                return fail("OPTION_NOT_AVAILABLE", invalid=True)
            self._store(spec.label, option["id"], option["label"])
        elif op == "select_option":
            if spec.kind not in ("select", "radio"):
                return fail("UNSUPPORTED", invalid=True)
            if action["option_id"] not in {oid for oid, _ in self.options(spec)}:
                return fail("OPTION_NOT_AVAILABLE", invalid=True)
            self._store(spec.label, action["option_id"])
        elif op == "select_many":
            if spec.kind != "multiselect":
                return fail("UNSUPPORTED", invalid=True)
            ids = {oid for oid, _ in self.options(spec)}
            if not set(action["option_ids"]) <= ids:
                return fail("OPTION_NOT_AVAILABLE", invalid=True)
            self._store(spec.label, sorted(action["option_ids"]))
        elif op == "set_value":
            if spec.kind not in ("text", "textarea", "number", "date", "checkbox"):
                return fail("UNSUPPORTED", invalid=True)
            self._store(spec.label, action["value"])
        observed = {"value": self.values[spec.label], "value_label": self.value_labels.get(spec.label)}
        return {"action_id": aid, "status": "applied", "observed": observed}

    def visible_values(self) -> dict[str, Any]:
        return {label: self.values[label] for label, spec in self.specs.items() if self.visible(spec)}
