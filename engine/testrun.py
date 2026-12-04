"""Which tests a ``check.sh`` run executed, read from its JUnit XML reports.

The repair loop (engine/repair.py) uses this to judge a green by its outcome, not
only by the shape of the diff: whatever way a repair excludes a test — a build
file line, a script edit, a tag, a profile — the test stops appearing in the
reports. ``compare`` turns that into a violation.

Reports are found by location, not configuration: any ``*.xml`` under a
``test-results/``, ``surefire-reports/`` or ``failsafe-reports/`` directory, or
named ``TEST-*.xml`` / ``junit*.xml``. Gradle and Maven write these by default;
pytest needs ``--junitxml=<gitignored path>/junit.xml`` and jest the
``jest-junit`` reporter. Only reports written since the run started count, so a
stale report from an earlier run can't vouch for a test that did not run.

A test id is ``<classname>#<name>``; its status is ``passed``, ``failed`` or
``skipped`` (``error`` counts as failed).
"""
import os
import xml.etree.ElementTree as ET

REPORT_DIRS = {"test-results", "surefire-reports", "failsafe-reports"}
SKIP_DIRS = {".git", "node_modules", ".gradle", ".specwork", ".venv", "venv", "__pycache__", ".tox", ".idea"}
MAX_LISTED = 10


def is_report(path):
    """True for a path that looks like a JUnit XML report."""
    norm = path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    if not name.endswith(".xml"):
        return False
    if name.startswith("TEST-") or name.startswith("junit"):
        return True
    return any(part in REPORT_DIRS for part in norm.split("/")[:-1])


def parse_junit(text):
    """``{test_id: status}`` from one JUnit XML document. Raises ValueError if unparsable."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(str(exc))
    results = {}
    for case in root.iter("testcase"):
        test_id = "{}#{}".format(case.get("classname", ""), case.get("name", ""))
        tags = {child.tag for child in case}
        if tags & {"failure", "error"}:
            status = "failed"
        elif "skipped" in tags:
            status = "skipped"
        else:
            status = "passed"
        # A test reported twice (reruns, several report files): failed wins, then passed.
        prev = results.get(test_id)
        if prev == "failed" or (prev == "passed" and status == "skipped"):
            continue
        results[test_id] = status
    return results


def find_reports(root, since):
    """Report paths under ``root`` modified at or after ``since`` (epoch seconds)."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if not is_report(path):
                continue
            try:
                if os.path.getmtime(path) >= since:
                    found.append(path)
            except OSError:
                continue
    return sorted(found)


def collect(root, since):
    """``(results, report_count)`` for the reports written since ``since``. Unreadable files are skipped."""
    results = {}
    count = 0
    for path in find_reports(root, since):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                parsed = parse_junit(f.read())
        except (OSError, ValueError):
            continue
        count += 1
        for test_id, status in parsed.items():
            prev = results.get(test_id)
            if prev == "failed" or (prev == "passed" and status == "skipped"):
                continue
            results[test_id] = status
    return results, count


def merge_ran(ran, results):
    """Fold one red run's ``results`` into ``ran`` = ``{test_id: "ran" | "skipped"}``.

    A test is "ran" once it executed (passed or failed) in any red run; it stays
    "skipped" only while every run skipped it.
    """
    merged = dict(ran)
    for test_id, status in results.items():
        if status == "skipped":
            merged.setdefault(test_id, "skipped")
        else:
            merged[test_id] = "ran"
    return merged


def _listed(ids):
    ids = sorted(ids)
    shown = ", ".join(ids[:MAX_LISTED])
    return shown + (" … (+{})".format(len(ids) - MAX_LISTED) if len(ids) > MAX_LISTED else "")


def compare(ran, reports_seen, current, current_reports):
    """Violations of a green run against what the red runs executed.

    ``ran``/``reports_seen`` come from the red runs; ``current``/``current_reports``
    from this run. Every test that executed on a red run must have executed again
    (not skipped, not missing). If the red runs produced reports and this one
    produced none, the tests may not have run at all.
    """
    if not reports_seen:
        return []
    if not current_reports:
        return ["check.sh wrote no test reports this run, but did on the failing run — "
                "the tests may not have run"]
    required = {t for t, s in ran.items() if s == "ran"}
    missing = {t for t in required if t not in current}
    skipped = {t for t in required if current.get(t) == "skipped"}
    found = []
    if missing:
        found.append("{} test(s) that ran on the failing run did not run: {}".format(
            len(missing), _listed(missing)))
    if skipped:
        found.append("{} test(s) that ran on the failing run are now skipped: {}".format(
            len(skipped), _listed(skipped)))
    return found
