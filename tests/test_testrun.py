import os
import shutil
import tempfile
import time
import unittest

from engine import testrun

REPORT = """<?xml version="1.0"?>
<testsuite name="PaymentServiceTest">
  <testcase classname="com.x.PaymentServiceTest" name="totals"/>
  <testcase classname="com.x.PaymentServiceTest" name="refunds"><failure message="x"/></testcase>
  <testcase classname="com.x.PaymentServiceTest" name="legacy"><skipped/></testcase>
  <testcase classname="com.x.PaymentServiceTest" name="boom"><error/></testcase>
</testsuite>
"""


class TestParse(unittest.TestCase):
    def test_statuses(self):
        self.assertEqual(testrun.parse_junit(REPORT), {
            "com.x.PaymentServiceTest#totals": "passed",
            "com.x.PaymentServiceTest#refunds": "failed",
            "com.x.PaymentServiceTest#legacy": "skipped",
            "com.x.PaymentServiceTest#boom": "failed",
        })

    def test_testsuites_root_and_duplicates(self):
        text = ('<testsuites><testsuite><testcase classname="a" name="t"><skipped/></testcase>'
                '</testsuite><testsuite><testcase classname="a" name="t"/></testsuite></testsuites>')
        self.assertEqual(testrun.parse_junit(text), {"a#t": "passed"})

    def test_unparsable(self):
        with self.assertRaises(ValueError):
            testrun.parse_junit("<testsuite>")


class TestIsReport(unittest.TestCase):
    def test_known_locations(self):
        for path in ("build/test-results/test/TEST-com.x.FooTest.xml",
                     "svc/target/surefire-reports/TEST-Foo.xml",
                     "target/failsafe-reports/foo.xml",
                     "reports/junit.xml",
                     "TEST-x.xml"):
            self.assertTrue(testrun.is_report(path), path)

    def test_other_xml(self):
        for path in ("pom.xml", "src/main/resources/app.xml", "build/test-results/out.txt"):
            self.assertFalse(testrun.is_report(path), path)


class TestCollect(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)

    def _write(self, rel, text, mtime=None):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        if mtime is not None:
            os.utime(path, (mtime, mtime))

    def test_only_reports_since_count(self):
        now = time.time()
        self._write("build/test-results/test/TEST-old.xml",
                    '<testsuite><testcase classname="a" name="old"/></testsuite>', mtime=now - 100)
        self._write("build/test-results/test/TEST-new.xml",
                    '<testsuite><testcase classname="a" name="new"/></testsuite>')
        self.assertEqual(testrun.collect(self.root, now - 10), ({"a#new": "passed"}, 1))

    def test_skips_noise_dirs_and_bad_files(self):
        self._write("node_modules/x/test-results/TEST-n.xml",
                    '<testsuite><testcase classname="n" name="t"/></testsuite>')
        self._write("build/test-results/TEST-bad.xml", "<testsuite>")
        self.assertEqual(testrun.collect(self.root, 0), ({}, 0))


class TestCompare(unittest.TestCase):
    RAN = {"a#t1": "ran", "a#t2": "ran", "a#old": "skipped"}

    def test_same_tests_pass(self):
        current = {"a#t1": "passed", "a#t2": "passed", "a#old": "skipped", "a#new": "passed"}
        self.assertEqual(testrun.compare(self.RAN, True, current, 1), [])

    def test_missing_test(self):
        found = testrun.compare(self.RAN, True, {"a#t1": "passed"}, 1)
        self.assertEqual(len(found), 1)
        self.assertIn("did not run: a#t2", found[0])

    def test_newly_skipped(self):
        found = testrun.compare(self.RAN, True, {"a#t1": "passed", "a#t2": "skipped"}, 1)
        self.assertIn("now skipped: a#t2", found[0])

    def test_reports_vanished(self):
        self.assertIn("no test reports", testrun.compare(self.RAN, True, {}, 0)[0])

    def test_no_reports_on_red_means_no_outcome_check(self):
        self.assertEqual(testrun.compare({}, False, {}, 0), [])

    def test_merge_ran(self):
        ran = testrun.merge_ran({}, {"a#t": "skipped", "a#u": "failed"})
        ran = testrun.merge_ran(ran, {"a#t": "passed"})
        self.assertEqual(ran, {"a#t": "ran", "a#u": "ran"})

    def test_long_lists_are_truncated(self):
        ran = {"a#t{}".format(i): "ran" for i in range(15)}
        self.assertIn("(+5)", testrun.compare(ran, True, {"x#y": "passed"}, 1)[0])


if __name__ == "__main__":
    unittest.main()
