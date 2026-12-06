"""Spec-conformance check: flag spec Behaviors that no test claims to cover.

A deterministic, token-free stand-in for an LLM "implementation vs spec"
review. Each Behavior in the spec carries a stable id (``1. **B1** — …``);
``/sdd/implement`` tags every test it writes with the id(s) it covers, qualified
by the spec slug (``// spec: <slug>#B1`` or ``spec: <slug>#B1, B3`` in a display
name). Ids are only unique within one spec, so the slug keeps a tag meaningful
after the feature closes. A bare ``spec: B1`` does not count — every spec has a
B1, so a bare tag from another feature reaching this branch would cover this
spec's B1. It is reported as a warning to qualify instead. This module diffs the
branch, collects the tags from *added* test lines only, and reports the
Behavior ids nobody tagged.

Tag grammar: ``spec:`` followed by comma-separated items, each ``[<slug>#]B<n>``.
A slug applies to the bare ids that follow it in the same tag
(``spec: a#B1, B3`` -> ``a#B1``, ``a#B3``). A tag naming another slug does not
cover this spec.

Advisory by design: ``check`` always returns 0 and fails open. A spec with no
Behavior ids (older specs) is a silent no-op. Only added lines count, so tags
left in a test file by earlier features cannot satisfy this feature's ids.

Wired as ``python3 -m engine.cli conformance-check <slug>`` from
``commands/commit.sh``.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path, PurePosixPath

from engine.persistence import SPECWORK

_BEHAVIOR_ID = re.compile(r"\*\*B(\d+)\*\*")
_ITEM = r"(?:[a-z0-9][a-z0-9-]*#)?B\d+"
_TAG = re.compile(r"spec:\s*({0}(?:\s*,\s*{0})*)".format(_ITEM), re.IGNORECASE)
_TAG_ITEM = re.compile(r"(?:([a-z0-9][a-z0-9-]*)#)?B(\d+)", re.IGNORECASE)

# Generic test-file patterns for stacks the coverage gate has no convention for.
_TEST_DIRS = ("tests", "test", "__tests__")


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------

def behavior_ids(spec_text: str) -> list[str]:
    """Ordered, de-duplicated Behavior ids (``B1``…) from the ``## Behavior`` section only."""
    ids: list[str] = []
    in_section = False
    for line in spec_text.splitlines():
        if line.startswith("## "):
            in_section = line.strip() == "## Behavior"
            continue
        if in_section:
            for n in _BEHAVIOR_ID.findall(line):
                bid = "B" + n
                if bid not in ids:
                    ids.append(bid)
    return ids


def parse_tags(lines: list[str]) -> set[tuple[str | None, str]]:
    """Set of ``(slug_or_None, "B<n>")`` pairs from ``spec:`` tags in ``lines``.

    A slug carries over to the bare ids after it within the same tag.
    """
    found: set[tuple[str | None, str]] = set()
    for line in lines:
        for group in _TAG.findall(line):
            current = None
            for slug, n in _TAG_ITEM.findall(group):
                if slug:
                    current = slug.lower()
                found.add((current, "B" + n))
    return found


def tags_in(lines: list[str], slug: str | None = None) -> set[str]:
    """Behavior ids tagged in ``lines`` that count for spec ``slug``.

    Only ``<slug>#B<n>`` with a matching slug counts; bare tags do not (see
    :func:`bare_tags`). With ``slug=None`` every tag counts.
    """
    if not slug:
        return {bid for _, bid in parse_tags(lines)}
    want = slug.lower()
    return {bid for tag_slug, bid in parse_tags(lines) if tag_slug == want}


def bare_tags(lines: list[str]) -> list[str]:
    """Behavior ids tagged without a slug (``spec: B2``), sorted by number."""
    ids = {bid for tag_slug, bid in parse_tags(lines) if tag_slug is None}
    return sorted(ids, key=lambda b: int(b[1:]))


def is_test_file(path: str, stack: str) -> bool:
    """True for test files: the coverage-gate conventions plus generic patterns."""
    from engine.coverage import is_test_path

    p = path.replace("\\", "/")
    if is_test_path(p, stack):
        return True
    pure = PurePosixPath(p)
    name = pure.name
    stem = name.split(".")[0]
    if stem.startswith("test_") or stem.endswith("_test"):
        return True
    parts = name.split(".")
    if len(parts) >= 3 and parts[-2] in ("test", "spec"):
        return True
    return any(d in _TEST_DIRS for d in pure.parts[:-1])


def added_lines_by_file(diff_text: str) -> dict[str, list[str]]:
    """Map file path -> list of added lines, from ``git diff`` unified output."""
    result: dict[str, list[str]] = {}
    current = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = target[2:] if target.startswith("b/") else None
            if current is not None:
                result.setdefault(current, [])
            continue
        if current is not None and line.startswith("+"):
            result[current].append(line[1:])
    return result


def uncovered(ids: list[str], covered: set[str]) -> list[str]:
    """Behavior ids (in spec order) with no covering tag."""
    return [i for i in ids if i not in covered]


# ---------------------------------------------------------------------------
# Thin git / fs wrappers (impure)
# ---------------------------------------------------------------------------

def _git(args: list[str]) -> str:
    try:
        out = subprocess.check_output(["git"] + args, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""
    return out.decode("utf-8", "replace")


def _base_branch(slug: str) -> str:
    state = SPECWORK / "_state" / f"{slug}-state.json"
    try:
        return json.loads(state.read_text(encoding="utf-8")).get("base_branch", "")
    except (ValueError, OSError):
        return ""


def added_test_lines(slug: str, stack: str) -> list[str]:
    """Test lines added on this branch (committed or not), plus untracked test files."""
    base = _base_branch(slug)
    merge_base = _git(["merge-base", base, "HEAD"]).strip() if base else ""
    diff = _git(["diff", "-U0", merge_base or "HEAD"])
    lines: list[str] = []
    for path, added in added_lines_by_file(diff).items():
        if is_test_file(path, stack):
            lines.extend(added)
    for path in _git(["ls-files", "--others", "--exclude-standard"]).splitlines():
        if path.strip() and is_test_file(path, stack):
            try:
                lines.extend(Path(path).read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                continue
    return lines


def covered_ids(slug: str, stack: str) -> set[str]:
    """Behavior ids tagged ``spec: <slug>#B<n>`` in test lines added on this branch."""
    return tags_in(added_test_lines(slug, stack), slug)


def check(slug: str) -> int:
    """Print uncovered Behavior ids. Never raises; always returns 0."""
    try:
        from engine.gates import detect_stack

        spec = SPECWORK / "_spec" / f"{slug}-spec.md"
        if not spec.exists():
            return 0
        ids = behavior_ids(spec.read_text(encoding="utf-8"))
        if not ids:
            return 0
        lines = added_test_lines(slug, detect_stack())
        missing = uncovered(ids, tags_in(lines, slug))
        bare = bare_tags(lines)
        if bare:
            print(f"⚠ Spec conformance: unqualified tag(s) `spec: {', '.join(bare)}` do not count — "
                  f"every spec has these ids; write `spec: {slug}#B<n>`")
        if missing:
            print(f"⚠ Spec conformance: {len(missing)} of {len(ids)} Behavior(s) have no test "
                  f"tagged `spec: {slug}#B<n>`: {', '.join(missing)}")
        else:
            print(f"✓ Spec conformance: all {len(ids)} Behavior(s) have a tagged test")
    except Exception:
        pass
    return 0
