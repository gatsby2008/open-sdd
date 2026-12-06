"""Repair loop for a red ``commands/check.sh`` in ``/sdd/mr``: state, attempt cap and metric guard.

When ``check.sh`` fails before a push, ``/sdd/mr`` may repair the code: fix,
re-check, at most ``MAX_ATTEMPTS``. ``check.sh`` is the loop's metric, and a loop
is only as good as a metric it cannot edit — "fixing" a red build by deleting an
assertion, skipping a test or deselecting it in a config raises the number
without fixing the code.

The guard compares the working tree with ``base`` (``HEAD`` when the loop
opened) and rejects:

  - any change to ``commands/check.sh``;
  - any change to a test-runner config (``pytest.ini``, ``conftest.py``,
    ``jest.config.*``, ``.mocharc*`` …);
  - in shared build files (``pyproject.toml``, ``package.json``, ``pom.xml``,
    ``build.gradle`` …), an added line that excludes or deselects tests;
  - a removed or modified line in an existing test file, or a deleted one
    (renames count as deletions — conservative on purpose);
  - a skip/disable/focus marker on an added test line (``@Disabled``,
    ``pytest.mark.skipif``, ``assumeTrue(``, ``it.only(``, ``t.Skip(`` …).

State lives in the git dir, one file per branch
(``open-sdd-repair-<branch>-<hash>.json``), never in ``.specwork/`` and never
committed: ``base``, ``attempts``, ``untracked_at_open`` (ignored by the guard
and by ``green``), ``checked_tree`` (re-checking the same red content costs no
attempt), ``reruns`` (how many times that unchanged content was re-checked —
capped at ``MAX_FREE_RERUNS``, so a flaky suite can't keep the loop spinning for
free), ``green_tree``, ``flaky`` (content that went red passed with no change;
reported in the MR description) and, for the outcome check, ``ran``,
``reports_seen`` and ``last_red_at``. Opening a loop prunes the state of deleted
branches. ``commands/mr.sh`` — the only place that pushes — drives it: it runs
``pre`` before ``check.sh`` (guard + attempt count), ``red`` on a failure and
``green`` on a pass, and pushes only after ``green`` closed the loop. While a
loop is open it also skips the rebase, so the base never moves under the guard.

The guard checks the diff's shape; the outcome check (:mod:`engine.testrun`)
checks what ran. ``pre`` notes when each check.sh run starts (a run file beside
the state); each red run folds the tests its JUnit XML reports show as executed
into ``ran``; ``green`` then requires every one of them to have executed again —
so a test excluded by any route (a build-file line, a script, a tag) shows up as
missing. Projects whose check.sh writes no reports get the diff guard only.

A red run also leaves a ``repair_pending`` marker in the pipeline's
``.specwork/_state/<slug>-state.json``, a second place the loop's state does not
live. Deleting or corrupting the state file would otherwise read as "no loop":
``green`` would return 0 without running the guard and ``/sdd/mr`` would push. With
the marker, ``green`` refuses and reports the missing state. Only ``green``
closing the loop or ``repair-reset`` clears it. Without a pipeline for the
branch, behavior is unchanged.

This raises the bar; it is not tamper-proof (a human can ``repair-reset``, and
nothing stops a raw ``git push`` or an edit to the state files — open-sdd has no
tool hooks).

Wired as ``python3 -m engine.cli repair-<cmd>``:
  repair-red             check.sh failed: open the loop (or count the failure); rc 3 = attempts exhausted
  repair-pre             before check.sh: note the run start, guard + count the attempt (or the free
                         re-run); prints NONE | RUN_CHECK | SKIP_CHECK; rc 1 = guard violation,
                         attempts or free re-runs exhausted
  repair-green           check.sh passed: rc 0 = closed, push may proceed (prints ``MR_NOTE: …`` after
                         a flaky pass) · 4 = commit first · 1 = violation, tests that did not re-run,
                         or the state of a loop that went red is gone
  repair-reset           drop the loop (a human decided to fix it by hand)
  repair-status          print the state JSON, or "none"
  repair-guard <base>    just the guard: rc 0 clean · 1 violations · 2 bad ref
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

MAX_ATTEMPTS = 3
MAX_FREE_RERUNS = 2
STATE_PREFIX = "open-sdd-repair"
CHECK_SCRIPT = "commands/check.sh"

# Test-runner configs: any change is rejected.
TEST_CONFIG_NAMES = {"pytest.ini", "conftest.py", "junit-platform.properties", ".rspec"}
TEST_CONFIG_PREFIXES = ("jest.config.", "vitest.config.", ".mocharc", "karma.conf.",
                        "playwright.config.", "cypress.config.", "phpunit.xml")
# Shared build files: only added lines that exclude/deselect tests are rejected.
BUILD_FILES = {"pyproject.toml", "setup.cfg", "tox.ini", "package.json", "pom.xml",
               "build.gradle", "build.gradle.kts"}
TEST_EXCLUSION = re.compile(
    r"deselect|--ignore|\baddopts\b|testPathIgnorePatterns|modulePathIgnorePatterns|testIgnore"
    r"|\bexcludes?\b|skipTests|maven\.test\.skip|passWithNoTests|--testNamePattern|\s-[km]\s",
    re.IGNORECASE,
)
SKIP_MARKER = re.compile(
    r"@Disabled\b|@Ignore\b|@pytest\.mark\.(?:skip|skipif|xfail)\b|@unittest\.skip|@unittest\.expectedFailure"
    r"|@expectedFailure\b|\bpytest\.(?:skip|importorskip)\(|\bself\.skipTest\(|\bSkipTest\("
    r"|\bAssume\.assume|\bassume(?:True|False|That)\("
    r"|\b(?:it|test|describe|context)\.(?:skip|todo|only)\(|\b[xf](?:it|describe|test)\("
    r"|\bt\.Skip(?:Now|f)?\(|#\[ignore\]"
)


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------

def parse_name_status(text):
    """``git diff --name-status -z --no-renames`` output → ``{path: status}``."""
    parts = [p for p in text.split("\0") if p]
    return {parts[i + 1]: parts[i][0] for i in range(0, len(parts) - 1, 2)}


def parse_hunks(diff_text):
    """(removed, added) lines of a single-file ``git diff -U0``; headers before the first ``@@`` are skipped."""
    removed, added = [], []
    in_hunks = False
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            in_hunks = True
            continue
        if not in_hunks:
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed, added


def skip_markers(lines):
    """The lines that skip, disable or focus tests."""
    return [line.strip() for line in lines if SKIP_MARKER.search(line)]


def is_test_config(path):
    name = PurePosixPath(path).name
    return name in TEST_CONFIG_NAMES or name.startswith(TEST_CONFIG_PREFIXES)


def is_build_file(path):
    return PurePosixPath(path).name in BUILD_FILES


def violations(changes, is_test):
    """Violation messages for ``changes`` = ``{path: {"status": A|M|D, "removed": [...], "added": [...]}}``."""
    found = []
    for path in sorted(changes):
        change = changes[path]
        status, removed, added = change["status"], change["removed"], change["added"]
        if path == CHECK_SCRIPT:
            found.append("{} was modified — the repair loop may not change its own metric".format(path))
            continue
        if is_test_config(path):
            found.append("{}: test-runner config changed".format(path))
            continue
        if is_build_file(path):
            for line in added:
                if TEST_EXCLUSION.search(line):
                    found.append("{}: test exclusion added — {}".format(path, line.strip()))
            continue
        if not is_test(path):
            continue
        if status == "D":
            found.append("{}: existing test file deleted (or renamed)".format(path))
            continue
        if status == "M" and removed:
            found.append("{}: {} existing line(s) removed or modified".format(path, len(removed)))
        for marker in skip_markers(added):
            found.append("{}: skip marker added — {}".format(path, marker))
    return found


def state_name(branch):
    """Per-branch state file name: sanitized branch + a short hash, so ``a/b`` and ``a_b`` never collide."""
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in branch)
    return "{}-{}-{}.json".format(STATE_PREFIX, safe, hashlib.sha1(branch.encode("utf-8")).hexdigest()[:8])


def counts_attempt(state, worktree_tree):
    """A re-check costs an attempt only when the content changed since the last red check."""
    return state.get("checked_tree") != worktree_tree


def uncommitted(tracked, untracked, preexisting):
    """Paths still to commit: changed tracked files plus untracked ones that were not there when the loop opened."""
    before = set(preexisting)
    return sorted(set(tracked) | {p for p in untracked if p not in before})


def stale_states(states, branches):
    """State file names (from ``{name: branch}``) whose branch no longer exists. Unknown branch → kept."""
    return sorted(name for name, branch in states.items() if branch and branch not in branches)


def next_step(state, worktree_tree):
    """What ``pre`` decides for an open loop: ``SKIP_CHECK`` (this exact tree already passed),
    ``EXHAUSTED`` (no attempts left), ``RERUNS_EXHAUSTED`` (the unchanged red content was
    already re-checked ``MAX_FREE_RERUNS`` times) or ``RUN_CHECK``."""
    if state.get("green_tree") and state["green_tree"] == worktree_tree:
        return "SKIP_CHECK"
    if state.get("attempts", 0) >= MAX_ATTEMPTS:
        return "EXHAUSTED"
    if not counts_attempt(state, worktree_tree) and state.get("reruns", 0) >= MAX_FREE_RERUNS:
        return "RERUNS_EXHAUSTED"
    return "RUN_CHECK"


def flaky_note(flaky):
    """The MR-description line for a flaky pass recorded by ``green``, or ""."""
    if not flaky:
        return ""
    return ("- Flaky suite: `check.sh` failed, then passed on unchanged content "
            "(tree {}) during the repair loop — a test is likely flaky.".format(str(flaky.get("tree", "?"))[:8]))


# ---------------------------------------------------------------------------
# Thin git / fs wrappers (impure)
# ---------------------------------------------------------------------------

def _git(args, env=None):
    out = subprocess.run(["git"] + args, capture_output=True, check=True, env=env)
    return out.stdout.decode("utf-8", "replace")


def _detect_stack():
    try:
        from engine.gates import detect_stack
        return detect_stack()
    except Exception:
        return "unknown"


def current_branch():
    return _git(["rev-parse", "--abbrev-ref", "HEAD"]).strip() or "HEAD"


def state_file():
    """One loop per branch: ``<git-dir>/open-sdd-repair-<branch>-<hash>.json``."""
    return Path(_git(["rev-parse", "--git-path", state_name(current_branch())]).strip())


def _pipeline_state_file():
    """This branch's pipeline state.json (exact ``branch`` match), or None."""
    try:
        from engine.persistence import SPECWORK
        branch = current_branch()
        for f in sorted((SPECWORK / "_state").glob("*-state.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(data, dict) and data.get("branch") == branch:
                return f
    except (OSError, subprocess.CalledProcessError):
        pass
    return None


def _update_pipeline_state(change):
    """Apply ``change(data)`` to this branch's state.json and save it when it returns True. Best effort."""
    path = _pipeline_state_file()
    if path is None:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if change(data):
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError):
        pass


def _mark_pending(base):
    """Note in the pipeline's state.json that check.sh went red and a loop opened at ``base``."""
    def change(data):
        if data.get("repair_pending"):
            return False
        data["repair_pending"] = {"base": base, "at": datetime.now(timezone.utc).isoformat()}
        return True
    _update_pipeline_state(change)


def _clear_pending():
    _update_pipeline_state(lambda data: data.pop("repair_pending", None) is not None)


def _pending():
    """The ``repair_pending`` block ({base, at}) of this branch's pipeline, or None."""
    path = _pipeline_state_file()
    try:
        pending = json.loads(path.read_text(encoding="utf-8")).get("repair_pending") if path else None
    except (ValueError, OSError):
        return None
    return pending if isinstance(pending, dict) else None


def run_file():
    """When the current check.sh run started: ``<git-dir>/open-sdd-repair-run-<branch>-<hash>.json``."""
    name = state_name(current_branch()).replace(STATE_PREFIX + "-", STATE_PREFIX + "-run-", 1)
    return Path(_git(["rev-parse", "--git-path", name]).strip())


def mark_run_start():
    """Note that check.sh is about to run (best effort; read by ``red`` and ``green``)."""
    try:
        run_file().write_text(json.dumps({"branch": current_branch(), "started_at": time.time()}) + "\n",
                              encoding="utf-8")
    except (OSError, subprocess.CalledProcessError):
        pass


def run_started_at():
    try:
        return float(json.loads(run_file().read_text(encoding="utf-8")).get("started_at"))
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        return None


def repo_root():
    return _git(["rev-parse", "--show-toplevel"]).strip() or "."


def outcome_since(state):
    """Reports count from this run's start (whole second, for coarse mtimes), never from before the last red."""
    started = run_started_at()
    floor = int(started) if started is not None else 0
    return max(floor, state.get("last_red_at", 0))


def record_red_outcome(state):
    """Fold the failing run's executed tests into ``state`` (in place)."""
    from engine import testrun
    started = run_started_at()
    if started is None:
        return
    results, count = testrun.collect(repo_root(), max(int(started), state.get("last_red_at", 0)))
    state["ran"] = testrun.merge_ran(state.get("ran", {}), results)
    state["reports_seen"] = bool(state.get("reports_seen")) or count > 0


def outcome_violations(state):
    """What the green run failed to re-run, per the JUnit reports (see ``testrun.compare``)."""
    from engine import testrun
    current, count = testrun.collect(repo_root(), outcome_since(state))
    return testrun.compare(state.get("ran", {}), bool(state.get("reports_seen")), current, count)


def prune_stale_states():
    """Delete loop state left behind by deleted branches. Best effort."""
    try:
        directory = state_file().parent
        branches = set(_git(["for-each-ref", "--format=%(refname:short)", "refs/heads"]).split())
        states = {}
        for f in directory.glob(STATE_PREFIX + "-*.json"):
            try:
                states[f.name] = json.loads(f.read_text(encoding="utf-8")).get("branch", "")
            except (ValueError, OSError):
                continue
        for name in stale_states(states, branches):
            (directory / name).unlink()
    except (OSError, subprocess.CalledProcessError):
        pass


def load_state():
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
    except (ValueError, OSError, subprocess.CalledProcessError):
        return None
    return data if isinstance(data, dict) and data.get("base") else None


def save_state(state):
    state_file().write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def clear_state():
    try:
        state_file().unlink()
    except (OSError, subprocess.CalledProcessError):
        pass


def worktree_tree():
    """Tree sha of the working tree as ``git add -A`` would stage it (gitignored files excluded)."""
    fd, index = tempfile.mkstemp(prefix="open-sdd-repair-index-")
    os.close(fd)
    try:
        env = dict(os.environ, GIT_INDEX_FILE=index)
        _git(["read-tree", "HEAD"], env=env)
        _git(["add", "-A"], env=env)
        return _git(["write-tree"], env=env).strip()
    finally:
        os.unlink(index)


def tracked_changes():
    """Tracked paths that differ from HEAD, staged or not."""
    return [p for p in _git(["diff", "--name-only", "-z", "HEAD"]).split("\0") if p]


def untracked_files():
    return [p for p in _git(["ls-files", "--others", "--exclude-standard", "-z"]).split("\0") if p]


def collect_changes(base, preexisting=()):
    """``{path: {status, removed, added}}`` from ``base`` to the working tree.

    Untracked files count as added, except ``preexisting`` ones (untracked before
    the loop opened — not part of the repair, and not worth reading).
    """
    before = set(preexisting)
    changes = {}
    for path, status in parse_name_status(_git(["diff", "--name-status", "-z", "--no-renames", base])).items():
        removed, added = parse_hunks(_git(["diff", "-U0", "--no-color", "--no-renames", base, "--", path]))
        changes[path] = {"status": status, "removed": removed, "added": added}
    for path in untracked_files():
        if path in before:
            continue
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        changes[path] = {"status": "A", "removed": [], "added": text.splitlines()}
    return changes


def guard(base, preexisting=()):
    """Violations of the working tree against ``base``. Raises ValueError on an unknown ref."""
    from engine.conformance import is_test_file

    try:
        _git(["rev-parse", "--verify", "--quiet", base + "^{commit}"])
    except subprocess.CalledProcessError:
        raise ValueError("unknown ref {!r}".format(base))
    stack = _detect_stack()
    return violations(collect_changes(base, preexisting), lambda p: is_test_file(p, stack))


# ---------------------------------------------------------------------------
# Loop steps
# ---------------------------------------------------------------------------

def _print_violations(found):
    print("✗ Repair rejected — the change touches the metric:")
    for v in found:
        print("  - " + v)
    print("  Nothing is pushed while the repair is open. Revert those changes, or")
    print("  have a human decide (`python3 -m engine.cli repair-reset` drops the loop).")


def red():
    """check.sh failed. Opens the loop on the first failure. rc 0 = attempts left · 3 = exhausted."""
    state = load_state()
    if state is None:
        state = {"base": _git(["rev-parse", "HEAD"]).strip(), "attempts": 0,
                 "branch": current_branch(), "untracked_at_open": untracked_files(),
                 "checked_tree": worktree_tree(), "opened_at": datetime.now(timezone.utc).isoformat()}
        record_red_outcome(state)
        state["last_red_at"] = time.time()
        save_state(state)
        _mark_pending(state["base"])
        prune_stale_states()
        print("REPAIR_BASE={}".format(state["base"]))
        print("Repair loop opened — up to {} attempts.".format(MAX_ATTEMPTS))
        return 0
    state.pop("green_tree", None)
    state["checked_tree"] = worktree_tree()
    record_red_outcome(state)
    state["last_red_at"] = time.time()
    save_state(state)
    _mark_pending(state["base"])
    used = state.get("attempts", 0)
    print("REPAIR_BASE={}".format(state["base"]))
    if used >= MAX_ATTEMPTS:
        print("✗ check.sh still fails after {} repair attempts. Nothing was pushed.".format(used))
        print("  Review the changes by hand; `python3 -m engine.cli repair-reset` drops the loop once you have.")
        return 3
    print("Repair attempt {}/{} failed — {} left.".format(used, MAX_ATTEMPTS, MAX_ATTEMPTS - used))
    return 0


def pre():
    """Before running check.sh. Prints NONE | RUN_CHECK | SKIP_CHECK; rc 1 on a violation or exhausted loop."""
    mark_run_start()
    state = load_state()
    if state is None:
        print("NONE")
        return 0
    found = guard(state["base"], state.get("untracked_at_open", []))
    if found:
        _print_violations(found)
        return 1
    tree = worktree_tree()
    step = next_step(state, tree)
    if step == "EXHAUSTED":
        print("✗ All {} repair attempts are used. Nothing was pushed.".format(MAX_ATTEMPTS))
        print("  Review the changes by hand; `python3 -m engine.cli repair-reset` drops the loop once you have.")
        return 1
    if step == "RERUNS_EXHAUSTED":
        print("✗ check.sh was already re-run {} times on this unchanged content. Nothing was pushed.".format(
            MAX_FREE_RERUNS))
        print("  Change the code (that costs an attempt), or hand it to a human: "
              "`python3 -m engine.cli repair-reset`.")
        return 1
    if step == "RUN_CHECK":
        if counts_attempt(state, tree):
            state["attempts"] = state.get("attempts", 0) + 1
            state["reruns"] = 0
        else:
            state["reruns"] = state.get("reruns", 0) + 1
        save_state(state)
    print(step)
    return 0


def green():
    """check.sh passed. rc 0 = loop closed (or none open) · 4 = commit the repair first ·
    1 = violation, tests that did not re-run, or the state of a loop that went red is gone."""
    state = load_state()
    if state is None:
        pending = _pending()
        if pending:
            print("✗ check.sh went red at {} (repair base {}), but the repair loop's state is gone — "
                  "deleted or corrupted outside engine/repair.py.".format(
                      pending.get("at", "?"), str(pending.get("base", "?"))[:8]))
            print("  The guard cannot vouch for this green. Nothing was pushed. Review the changes since")
            print("  that base by hand, then `python3 -m engine.cli repair-reset` and re-run /sdd/mr.")
            return 1
        return 0
    preexisting = state.get("untracked_at_open", [])
    found = guard(state["base"], preexisting)
    if found:
        _print_violations(found)
        return 1
    tree = worktree_tree()
    if state.get("green_tree") != tree:
        found = outcome_violations(state)
        if found:
            _print_violations(found)
            return 1
    if tree == state.get("checked_tree") and not state.get("flaky"):
        # The content that went red passed with no change: the suite is flaky.
        state["flaky"] = {"tree": tree, "at": datetime.now(timezone.utc).isoformat()}
        save_state(state)
    pending = uncommitted(tracked_changes(), untracked_files(), preexisting)
    if pending:
        state["green_tree"] = tree
        save_state(state)
        print("✓ check.sh is green after repair attempt {}, but the repair is not committed:".format(
            state.get("attempts", 0)))
        for path in pending:
            print("  - " + path)
        print("  Stage them (new files included — /sdd/commit only stages tracked files) and")
        print("  commit with /sdd/commit, then re-run /sdd/mr:")
        print("    git add -- " + " ".join(shlex.quote(p) for p in pending))
        print("  This exact content will not be re-checked.")
        return 4
    clear_state()
    _clear_pending()
    print("✓ Repair loop closed — check.sh green, guard clean.")
    note = flaky_note(state.get("flaky"))
    if note:
        print("MR_NOTE: " + note)
    return 0


def is_open():
    try:
        return load_state() is not None
    except Exception:
        return False


def run(cmd, args):
    """Entry point for ``engine.cli repair-<cmd>``."""
    try:
        if cmd == "guard" and len(args) == 1:
            try:
                found = guard(args[0])
            except ValueError as exc:
                print("✗ repair guard: {}".format(exc), file=sys.stderr)
                return 2
            if found:
                _print_violations(found)
                return 1
            print("✓ Repair guard: check.sh, test configs and existing tests untouched")
            return 0
        if cmd == "red" and not args:
            return red()
        if cmd == "pre" and not args:
            return pre()
        if cmd == "green" and not args:
            return green()
        if cmd == "reset" and not args:
            clear_state()
            _clear_pending()
            print("Repair loop dropped.")
            return 0
        if cmd == "status" and not args:
            state = load_state()
            print(json.dumps(state) if state else "none")
            return 0
    except subprocess.CalledProcessError as exc:
        print("✗ repair: git failed: {}".format(exc), file=sys.stderr)
        return 2
    print("Usage: repair-red|repair-pre|repair-green|repair-reset|repair-status | repair-guard <base-ref>",
          file=sys.stderr)
    return 2
