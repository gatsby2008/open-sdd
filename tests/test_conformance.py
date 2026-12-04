import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from engine import conformance


SPEC = """# x — y

## Summary

Mentions **B9** here, which must not count.

## Behavior

1. **B1** — first
2. **B2** — second
3. **B1** — duplicate id is reported once

## Open Questions

- [ ] **B7** not a behavior
"""


class TestBehaviorIds(unittest.TestCase):
    def test_ids_come_only_from_behavior_section(self):
        self.assertEqual(conformance.behavior_ids(SPEC), ["B1", "B2"])

    def test_spec_without_ids_is_empty(self):
        self.assertEqual(conformance.behavior_ids("## Behavior\n\n1. plain\n"), [])


class TestTags(unittest.TestCase):
    def test_single_and_multiple_tags(self):
        lines = ["// spec: B1", '@DisplayName("spec: B2, B4 - does it")', "no tag B5"]
        self.assertEqual(conformance.tags_in(lines), {"B1", "B2", "B4"})

    def test_slug_qualified_tags(self):
        lines = ["// spec: ir-70-consent#B1", '@DisplayName("spec: IR-70-Consent#B2, B4 - x")',
                 "# spec: other-feature#B3"]
        self.assertEqual(conformance.parse_tags(lines), {
            ("ir-70-consent", "B1"), ("ir-70-consent", "B2"),
            ("ir-70-consent", "B4"), ("other-feature", "B3")})

    def test_slug_carries_until_the_next_one(self):
        self.assertEqual(conformance.parse_tags(["# spec: a#B1, B2, b#B3, B4"]), {
            ("a", "B1"), ("a", "B2"), ("b", "B3"), ("b", "B4")})

    def test_bare_tags_have_no_slug(self):
        self.assertEqual(conformance.parse_tags(["# spec: B1, B2"]),
                         {(None, "B1"), (None, "B2")})

    def test_only_own_tags_count_for_a_slug(self):
        # A bare tag can't say whose B2 it is — another feature's would match too.
        lines = ["# spec: x#B1", "# spec: B2", "# spec: other#B3"]
        self.assertEqual(conformance.tags_in(lines, "x"), {"B1"})
        self.assertEqual(conformance.tags_in(lines, "X"), {"B1"})
        self.assertEqual(conformance.tags_in(lines), {"B1", "B2", "B3"})

    def test_bare_tags_are_listed_in_number_order(self):
        lines = ["# spec: B10, B2", "# spec: x#B1, B3", "# spec: B2"]
        self.assertEqual(conformance.bare_tags(lines), ["B2", "B10"])

    def test_uncovered_keeps_spec_order(self):
        self.assertEqual(conformance.uncovered(["B1", "B2", "B3"], {"B2"}), ["B1", "B3"])


class TestAddedLines(unittest.TestCase):
    def test_only_added_lines_are_collected(self):
        diff = (
            "diff --git a/t/test_a.py b/t/test_a.py\n"
            "--- a/t/test_a.py\n"
            "+++ b/t/test_a.py\n"
            "@@ -1 +1,2 @@\n"
            "-# spec: B1\n"
            " # spec: B2\n"
            "+# spec: B3\n"
            "diff --git a/gone.py b/gone.py\n"
            "--- a/gone.py\n"
            "+++ /dev/null\n"
            "-# spec: B4\n"
        )
        self.assertEqual(conformance.added_lines_by_file(diff), {"t/test_a.py": ["# spec: B3"]})


class TestIsTestFile(unittest.TestCase):
    def test_generic_patterns(self):
        for path in ("lib/tests/test_x.py", "pkg/x_test.go", "src/A.test.ts",
                     "src/A.spec.tsx", "test/helpers.js", "src/__tests__/a.js"):
            self.assertTrue(conformance.is_test_file(path, "unknown"), path)

    def test_production_files_are_not_tests(self):
        for path in ("engine/conformance.py", "src/App.tsx", "README.md"):
            self.assertFalse(conformance.is_test_file(path, "unknown"), path)

    def test_java_convention_reused(self):
        self.assertTrue(conformance.is_test_file(
            "svc/src/test/java/com/acme/FooServiceTest.java", "java"))


def _git(cwd, *args):
    subprocess.check_call(["git"] + list(args), cwd=cwd,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TestCheckEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_cwd = os.getcwd()
        _git(self.tmp, "init", "-q", "-b", "main")
        _git(self.tmp, "config", "user.email", "t@t")
        _git(self.tmp, "config", "user.name", "t")
        os.makedirs(os.path.join(self.tmp, "tests"))
        # A pre-existing test already tagged B1 by an older feature.
        self._write("tests/test_old.py", "# spec: B1\n")
        _git(self.tmp, "add", ".")
        _git(self.tmp, "commit", "-q", "-m", "base")
        _git(self.tmp, "checkout", "-q", "-b", "feature/x")
        os.makedirs(os.path.join(self.tmp, ".specwork", "_spec"))
        os.makedirs(os.path.join(self.tmp, ".specwork", "_state"))
        self._write(".specwork/_state/x-state.json", '{"base_branch": "main"}')
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(self.old_cwd)
        shutil.rmtree(self.tmp)

    def _write(self, rel, text):
        with open(os.path.join(self.tmp, rel), "w") as f:
            f.write(text)

    def _run(self):
        out = StringIO()
        with redirect_stdout(out):
            code = conformance.check("x")
        return code, out.getvalue()

    def test_reports_uncovered_ids_and_exits_zero(self):
        self._write(".specwork/_spec/x-spec.md", "## Behavior\n\n1. **B1** — a\n2. **B2** — b\n")
        self._write("tests/test_new.py", "# spec: x#B2\n")  # untracked file counts
        code, out = self._run()
        self.assertEqual(code, 0)
        # The old, unchanged B1 tag does not count; the new B2 tag does.
        self.assertTrue(out.rstrip().endswith("`: B1"), out)

    def test_slug_tags_count_and_other_slugs_do_not(self):
        self._write(".specwork/_spec/x-spec.md",
                    "## Behavior\n\n1. **B1** — a\n2. **B2** — b\n3. **B3** — c\n")
        self._write("tests/test_new.py", "# spec: x#B1, B3\n# spec: other#B2\n")
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn("`spec: x#B<n>`", out)
        self.assertTrue(out.rstrip().endswith("`: B2"), out)

    def test_bare_tags_warn_and_do_not_cover(self):
        self._write(".specwork/_spec/x-spec.md", "## Behavior\n\n1. **B1** — a\n2. **B2** — b\n")
        self._write("tests/test_new.py", "# spec: x#B1\n# spec: B2\n")
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn("unqualified tag(s) `spec: B2` do not count", out)
        self.assertIn("`spec: x#B<n>`", out)
        self.assertTrue(out.rstrip().endswith("`: B2"), out)  # still uncovered

    def test_no_warning_without_bare_tags(self):
        self._write(".specwork/_spec/x-spec.md", "## Behavior\n\n1. **B1** — a\n")
        self._write("tests/test_new.py", "# spec: x#B1\n")
        self.assertNotIn("unqualified", self._run()[1])

    def test_committed_branch_tags_count(self):
        self._write(".specwork/_spec/x-spec.md", "## Behavior\n\n1. **B1** — a\n")
        self._write("tests/test_old.py", "# spec: B1\n# spec: x#B1 again\n")
        _git(self.tmp, "commit", "-q", "-am", "feature work")
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn("✓", out)

    def test_spec_without_ids_is_silent(self):
        self._write(".specwork/_spec/x-spec.md", "## Behavior\n\n1. legacy behavior\n")
        self.assertEqual(self._run(), (0, ""))

    def test_missing_spec_is_silent(self):
        self.assertEqual(self._run(), (0, ""))


if __name__ == "__main__":
    unittest.main()
