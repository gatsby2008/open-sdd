"""Triage tier tables, the explicit tier override, and the plan-required rule.

``commands/triage.sh`` classifies the spec automatically. The classifier reads
keywords, so it can misfire — e.g. "does **not** publish to Kafka" still
matches ``kafka`` and lands the ticket in ``high-risk``. ``/sdd/spec --tier
<tier> "<reason>"`` forces a tier, in either direction:

  - the override is stored in ``path.json`` as an ``override`` block
    (``tier``, ``reason``, ``auto_tier``, ``auto_reason``) and rewrites
    ``ticket_type``, ``complexity``, ``recommended_path`` and ``skip``;
  - a reason is mandatory, so the decision stays auditable;
  - it is sticky: a later triage run re-applies it; ``--tier auto`` drops it.

The override's source of truth is a ``## Triage`` section at the end of the
spec, written and removed only by triage (:func:`write_spec_triage`). The spec
is what ``/sdd/mr`` publishes to ``docs/specs/``, so the reason outlives
``/sdd/close``, which wipes ``path.json``. ``path.json`` mirrors it for the gates;
an override that exists only there (recorded before it lived in the spec, or a
re-drafted spec) is copied back into the spec on the next run. Writing the
section restores the spec's mtime and never bumps ``spec_write_timestamp``, so
an override never marks a plan stale.

``plan_required`` is the rule behind ``/sdd/implement``'s plan-required gate:
a high-risk pipeline must have a plan before implementing. A forced tier wins
over the automatic one.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from engine.persistence import SPECWORK

COMPLEXITY = {"trivial": "LOW", "focused": "LOW", "standard": "MEDIUM", "high-risk": "HIGH"}

# Recommended path and skipped steps per tier — the table triage.sh writes.
PATHS = {
    "trivial":   ["f-commit", "f-mr"],
    "focused":   ["f-implement", "f-commit", "f-mr"],
    "standard":  ["f-plan", "f-implement", "f-commit", "f-mr"],
    "high-risk": ["f-plan", "f-implement", "f-test-design", "f-test-impl", "f-commit", "f-mr"],
}
_ALL_STEPS = ["f-plan", "f-implement", "f-test-design", "f-test-impl"]
SKIP = {tier: [s for s in _ALL_STEPS if s not in path] for tier, path in PATHS.items()}

TIERS = tuple(PATHS)


def apply_override(payload: dict, tier: str, reason: str) -> dict:
    """Return ``payload`` (a triage result) with ``tier`` forced. Raises ValueError on bad input."""
    if tier not in PATHS:
        raise ValueError(f"unknown tier {tier!r}; expected one of {', '.join(TIERS)}")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("a tier override needs a reason")
    auto = payload.get("override", {}) or {}
    return {
        **payload,
        "ticket_type": tier,
        "complexity": COMPLEXITY[tier],
        "recommended_path": list(PATHS[tier]),
        "skip": list(SKIP[tier]),
        "reason": f"override: {reason}",
        "override": {
            "tier": tier,
            "reason": reason,
            "auto_tier": auto.get("auto_tier", payload.get("ticket_type")),
            "auto_reason": auto.get("auto_reason", payload.get("reason")),
        },
    }


def read_override(path_json) -> dict | None:
    """The ``override`` block of an existing path.json, when valid; else None."""
    try:
        data = json.loads(Path(path_json).read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    override = data.get("override") if isinstance(data, dict) else None
    if isinstance(override, dict) and override.get("tier") in PATHS and str(override.get("reason", "")).strip():
        return override
    return None


TRIAGE_HEADING = "Triage"
TRIAGE_NOTE = "<!-- Written by /sdd/spec --tier; remove with /sdd/spec --tier auto. Do not edit by hand. -->"
_TRIAGE_RE = re.compile(rf"(?m)^## {TRIAGE_HEADING}\b")


def _section_body(text: str) -> str:
    m = re.search(rf"(?ms)^## {TRIAGE_HEADING}\b[^\n]*\n(.*?)(?=^## |\Z)", text)
    return m.group(1) if m else ""


def strip_triage_section(text: str) -> str:
    """``text`` without the ``## Triage`` section (heading through the next ``## ``)."""
    return re.sub(rf"(?ms)^## {TRIAGE_HEADING}\b.*?(?=^## |\Z)", "", text)


def render_triage_section(override: dict) -> str:
    """The spec's ``## Triage`` section for an ``override`` block."""
    reason = " ".join(str(override["reason"]).split())
    auto_reason = " ".join(str(override.get("auto_reason", "")).split())
    return (
        f"## {TRIAGE_HEADING}\n\n"
        f"{TRIAGE_NOTE}\n\n"
        f"- **Override**: {override['tier']}\n"
        f"- **Reason**: {reason}\n"
        f"- **Automatic tier**: {override.get('auto_tier', '')}\n"
        f"- **Automatic reason**: {auto_reason}\n"
    )


def read_spec_override(text: str) -> tuple[bool, dict | None]:
    """Parse the spec's ``## Triage`` section.

    Returns ``(present, override)``: ``present`` is whether the section exists;
    ``override`` is ``{"tier", "reason"[, "auto_tier", "auto_reason"]}`` or None
    when absent or malformed (unknown tier, empty reason).
    """
    if not _TRIAGE_RE.search(text):
        return False, None
    body = _section_body(text)
    found = {}
    for key, label in (("tier", "Override"), ("reason", "Reason"),
                       ("auto_tier", "Automatic tier"), ("auto_reason", "Automatic reason")):
        m = re.search(rf"(?m)^- \*\*{label}\*\*:[ \t]*(.*?)[ \t]*$", body)
        if m and m.group(1):
            found[key] = m.group(1)
    if found.get("tier") in PATHS and found.get("reason"):
        return True, found
    return True, None


def write_spec_triage(spec_path, override: dict | None) -> None:
    """Put (``override``) or remove (None) the spec's ``## Triage`` section, always last.

    Writes only when the text changes, and restores the spec's mtime so the
    mtime fallback of the plan-staleness gate does not see an edit.
    """
    spec_path = Path(spec_path)
    text = spec_path.read_text(encoding="utf-8")
    if not override and not _TRIAGE_RE.search(text):
        return
    body = strip_triage_section(text).rstrip("\n")
    new = body + "\n\n" + render_triage_section(override) if override else body + "\n"
    if new == text:
        return
    st = spec_path.stat()
    spec_path.write_text(new, encoding="utf-8")
    os.utime(spec_path, ns=(st.st_atime_ns, st.st_mtime_ns))


def mr_note(spec_text: str) -> str:
    """One MR-description line for the spec's tier override, or "" when there is none."""
    _, override = read_spec_override(spec_text)
    if not override:
        return ""
    auto = ""
    if override.get("auto_tier"):
        why = " — " + override["auto_reason"] if override.get("auto_reason") else ""
        auto = f" (classifier: `{override['auto_tier']}`{why})"
    return f"- Triage override: `{override['tier']}`{auto}. Reason: {override['reason']}"


def summary_line(payload: dict) -> str:
    line = f"Triage: {payload['ticket_type']} ({payload['complexity']}) — {payload['reason']}"
    override = payload.get("override")
    if override:
        line += (f"\nOverride: forced {override['tier']} "
                 f"(auto: {override['auto_tier']} — {override['auto_reason']})")
    return line


def plan_required(slug: str) -> bool:
    """True when the pipeline's tier — forced or automatic — is high-risk. No path.json → False."""
    try:
        data = json.loads((SPECWORK / "_state" / f"{slug}-path.json").read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return False
    if not isinstance(data, dict):
        return False
    override = data.get("override")
    if isinstance(override, dict) and override.get("tier") in PATHS:
        return override["tier"] == "high-risk"
    return data.get("ticket_type") == "high-risk"
