"""Tier override (/sdd/spec --tier) and the plan-required gate of /sdd/implement."""
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from engine import tier
from engine.cli import cmd_implement_check

REPO_ROOT = Path(__file__).resolve().parent.parent
TRIAGE = REPO_ROOT / "commands" / "triage.sh"

# "does not publish to Kafka" still matches the `kafka` keyword → high-risk.
KAFKA_SPEC = """# x — summary

## Behavior

1. **B1** — Returns the summary. It does not publish any event to Kafka.

## Implementation Context

- MenuController

## Expected Change Scope

- Expected layers touched: controller
- Expected files touched: 2

## Open Questions

"""

TRIVIAL_SPEC = KAFKA_SPEC.replace(
    "Returns the summary. It does not publish any event to Kafka.", "Fix a typo in the greeting message.")


class TierCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.getcwd()
        os.chdir(self._tmp.name)
        Path(".specwork/_spec").mkdir(parents=True)
        Path(".specwork/_state").mkdir(parents=True)
        Path(".specwork/_state/x-state.json").write_text('{"id": "x", "ticket_type": "feature"}\n')
        Path(".specwork/_state/x-rules.json").write_text("{}\n")
        Path(".specwork/_state/x-implementation-cache.json").write_text("{}\n")

    def tearDown(self):
        os.chdir(self._old)
        self._tmp.cleanup()

    def spec(self, body):
        Path(".specwork/_spec/x-spec.md").write_text(body)

    def triage(self, *args):
        return subprocess.run(["bash", str(TRIAGE), "x", *args], capture_output=True, text=True)

    def path_json(self):
        return json.loads(Path(".specwork/_state/x-path.json").read_text())

    def implement_check(self):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            rc = cmd_implement_check(["x"])
        return rc, out.getvalue()


class TestTierOverride(TierCase):
    def test_force_lower_tier(self):
        self.spec(KAFKA_SPEC)
        r = self.triage("--tier", "focused", "read-only; criterion 5 negates Kafka")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = self.path_json()
        self.assertEqual((d["ticket_type"], d["complexity"]), ("focused", "LOW"))
        self.assertEqual(d["recommended_path"], ["f-implement", "f-commit", "f-mr"])
        self.assertEqual(d["override"]["auto_tier"], "high-risk")
        self.assertIn("Override: forced focused (auto: high-risk", r.stderr)
        state = json.loads(Path(".specwork/_state/x-state.json").read_text())
        self.assertEqual(state["ticket_type"], "focused")

    def test_force_higher_tier(self):
        self.spec(TRIVIAL_SPEC)
        r = self.triage("--tier", "high-risk", "touches the billing contract")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = self.path_json()
        self.assertEqual(d["ticket_type"], "high-risk")
        self.assertEqual(d["override"]["auto_tier"], "trivial")
        self.assertIn("f-test-design", d["recommended_path"])

    def test_reason_is_mandatory_and_nothing_is_written(self):
        self.spec(KAFKA_SPEC)
        r = self.triage("--tier", "focused")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(Path(".specwork/_state/x-path.json").exists())

    def test_unknown_tier_is_rejected(self):
        self.spec(KAFKA_SPEC)
        self.assertEqual(self.triage("--tier", "huge", "r").returncode, 2)
        self.assertFalse(Path(".specwork/_state/x-path.json").exists())

    def test_override_is_sticky_and_auto_drops_it(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "focused", "negated Kafka")
        self.assertEqual(self.triage().returncode, 0)
        self.assertEqual(self.path_json()["ticket_type"], "focused")
        self.triage("--tier", "auto")
        d = self.path_json()
        self.assertEqual(d["ticket_type"], "high-risk")
        self.assertNotIn("override", d)

    def test_payload_shape_is_unchanged_besides_override(self):
        self.spec(KAFKA_SPEC)
        self.triage()
        auto_keys = set(self.path_json())
        self.triage("--tier", "standard", "r")
        self.assertEqual(set(self.path_json()) - auto_keys, {"override"})

    def test_apply_override_validates(self):
        with self.assertRaises(ValueError):
            tier.apply_override({"ticket_type": "focused"}, "huge", "r")
        with self.assertRaises(ValueError):
            tier.apply_override({"ticket_type": "focused"}, "focused", "  ")


class TestOverrideLivesInSpec(TierCase):
    """The override is recorded in the spec's ## Triage section, so it is
    published with the spec and survives /sdd/close wiping path.json."""

    SPEC = Path(".specwork/_spec/x-spec.md")

    def spec_text(self):
        return self.SPEC.read_text()

    def mr_note(self):
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        return subprocess.run(["python3", "-m", "engine.cli", "triage", "x", "--mr-note"],
                              capture_output=True, text=True, env=env)

    def test_force_writes_triage_section_last(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "focused", "negated Kafka\n mention")
        text = self.spec_text()
        self.assertTrue(text.startswith(KAFKA_SPEC.rstrip("\n")))
        self.assertTrue(text.rstrip().endswith(
            "- **Automatic reason**: high-risk keywords: event, kafka · 1 layer(s): controller · ~2 files expected"))
        self.assertIn("\n## Triage\n", text)
        self.assertIn("- **Override**: focused", text)
        self.assertIn("- **Reason**: negated Kafka mention", text)
        self.assertIn("- **Automatic tier**: high-risk", text)

    def test_spec_alone_keeps_the_override(self):
        # path.json wiped (/sdd/close, or a fresh checkout of the spec): the spec
        # section alone re-applies the override.
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "standard", "no eventing")
        Path(".specwork/_state/x-path.json").unlink()
        self.assertEqual(self.triage().returncode, 0)
        d = self.path_json()
        self.assertEqual(d["ticket_type"], "standard")
        self.assertEqual(d["override"]["reason"], "no eventing")
        self.assertEqual(d["override"]["auto_tier"], "high-risk")

    def test_spec_wins_over_path_json(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "standard", "from spec")
        p = Path(".specwork/_state/x-path.json")
        data = json.loads(p.read_text())
        data["override"] = {"tier": "trivial", "reason": "stale state"}
        p.write_text(json.dumps(data))
        self.triage()
        self.assertEqual(self.path_json()["override"]["reason"], "from spec")

    def test_path_json_only_override_is_copied_into_spec(self):
        self.spec(KAFKA_SPEC)
        Path(".specwork/_state/x-path.json").write_text(json.dumps(
            {"id": "x", "override": {"tier": "focused", "reason": "legacy reason"}}))
        self.triage()
        self.assertEqual(self.path_json()["ticket_type"], "focused")
        self.assertIn("- **Reason**: legacy reason", self.spec_text())

    def test_tier_auto_removes_triage_section(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "focused", "x")
        self.triage("--tier", "auto")
        self.assertEqual(self.spec_text(), KAFKA_SPEC.rstrip("\n") + "\n")
        self.triage()  # and it does not come back from path.json
        self.assertEqual(self.path_json()["ticket_type"], "high-risk")

    def test_rerun_without_override_leaves_spec_untouched(self):
        self.spec(KAFKA_SPEC)
        before = self.SPEC.stat().st_mtime_ns
        self.triage()
        self.assertEqual(self.spec_text(), KAFKA_SPEC)
        self.assertEqual(self.SPEC.stat().st_mtime_ns, before)

    def test_override_keeps_mtime_and_spec_write_timestamp(self):
        self.spec(KAFKA_SPEC)
        os.utime(self.SPEC, ns=(1_000_000_000, 1_000_000_000))
        state_before = Path(".specwork/_state/x-state.json").read_text()
        self.triage("--tier", "focused", "x")
        self.assertIn("## Triage", self.spec_text())
        self.assertEqual(self.SPEC.stat().st_mtime_ns, 1_000_000_000)
        state_after = json.loads(Path(".specwork/_state/x-state.json").read_text())
        self.assertEqual(state_after.get("spec_write_timestamp"),
                         json.loads(state_before).get("spec_write_timestamp"))

    def test_reason_does_not_feed_classification(self):
        self.spec(TRIVIAL_SPEC)
        self.triage("--tier", "focused", "touches the Kafka publisher")
        self.triage()
        self.assertEqual(self.path_json()["override"]["auto_tier"], "trivial")

    def test_malformed_section_is_reported_not_overwritten(self):
        bad = KAFKA_SPEC + "## Triage\n\n- **Override**: low\n- **Reason**: hand edit\n"
        self.spec(bad)
        r = self.triage()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("malformed ## Triage", r.stderr)
        self.assertEqual(self.spec_text(), bad)
        self.assertEqual(self.path_json()["ticket_type"], "high-risk")
        self.assertNotIn("override", self.path_json())

    def test_section_before_other_headings_is_moved_to_the_end(self):
        self.spec(KAFKA_SPEC.replace("## Open Questions",
                                     "## Triage\n\n- **Override**: standard\n- **Reason**: y\n\n## Open Questions"))
        self.triage()
        text = self.spec_text()
        self.assertEqual(text.count("## Triage"), 1)
        self.assertLess(text.index("## Open Questions"), text.index("## Triage"))
        self.assertEqual(self.path_json()["override"]["reason"], "y")

    def test_mr_note_names_the_override(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "focused", "negated Kafka mention")
        before = self.spec_text()
        r = self.mr_note()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(),
                         "- Triage override: `focused` (classifier: `high-risk` — "
                         "high-risk keywords: event, kafka · 1 layer(s): controller · ~2 files expected). "
                         "Reason: negated Kafka mention")
        self.assertEqual(self.spec_text(), before)  # read-only

    def test_mr_note_is_empty_without_override(self):
        self.spec(KAFKA_SPEC)
        self.triage()
        r = self.mr_note()
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(tier.mr_note("## Triage\n\n- **Override**: bogus\n"), "")

    def test_mr_note_without_a_spec_is_silent(self):
        r = self.mr_note()
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class TestPlanRequiredGate(TierCase):
    def test_high_risk_without_plan_is_blocked(self):
        self.spec(KAFKA_SPEC)
        self.triage()
        rc, out = self.implement_check()
        self.assertEqual(rc, 1)
        self.assertIn("PLAN_REQUIRED", out)

    def test_forcing_a_lower_tier_lifts_the_gate(self):
        self.spec(KAFKA_SPEC)
        self.triage("--tier", "focused", "negated Kafka")
        self.assertEqual(self.implement_check()[0], 0)

    def test_forcing_high_risk_engages_the_gate(self):
        self.spec(TRIVIAL_SPEC)
        self.triage()
        self.assertEqual(self.implement_check()[0], 0)
        self.triage("--tier", "high-risk", "billing")
        self.assertEqual(self.implement_check(), (1, "PLAN_REQUIRED\n"))

    def test_override_block_wins_over_ticket_type(self):
        Path(".specwork/_state/x-path.json").write_text(json.dumps(
            {"ticket_type": "high-risk", "override": {"tier": "focused", "reason": "r"}}))
        self.assertFalse(tier.plan_required("x"))

    def test_existing_plan_passes(self):
        self.spec(KAFKA_SPEC)
        self.triage()
        Path(".specwork/_plan").mkdir()
        Path(".specwork/_plan/x-plan.md").write_text("# plan\n")
        self.assertEqual(self.implement_check()[0], 0)

    def test_no_path_json_passes(self):
        self.spec(KAFKA_SPEC)
        self.assertEqual(self.implement_check()[0], 0)


if __name__ == "__main__":
    unittest.main()


class TestSingleTriage(TierCase):
    """triage.sh and `engine.cli triage` are the same implementation (engine/triage.py)."""

    def test_wrapper_and_cli_write_the_same_path_json(self):
        self.spec(KAFKA_SPEC)
        self.assertEqual(self.triage().returncode, 0)
        from_sh = self.path_json()
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        r = subprocess.run(["python3", "-m", "engine.cli", "triage", "x"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.path_json(), from_sh)
        self.assertEqual(json.loads(r.stdout), from_sh)

    def test_focused_is_low_with_skip(self):
        from engine.triage import classify
        result = classify(TRIVIAL_SPEC.replace("Fix a typo in the greeting message.", "Add a field."))
        self.assertEqual((result["ticket_type"], result["complexity"]), ("focused", "LOW"))
        self.assertEqual(result["skip"], ["f-plan", "f-test-design", "f-test-impl"])

    def test_mixed_case_keyword_matches(self):
        from engine.triage import classify
        spec = KAFKA_SPEC.replace("It does not publish any event to Kafka.", "Fetch with useSWR.")
        self.assertEqual(classify(spec)["ticket_type"], "high-risk")
