#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成入口测试：坏数据/空数据不得静默覆盖旧报告，CLI 参数必须严格校验。

运行:
  python -m unittest tests.test_cli -v
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from mcd_annual_review import cli  # noqa: E402


VALID_DATA = {
    "source": "mcd-mcp",
    "demo": False,
    "orders": [{
        "order_id": "A1",
        "datetime": "2026-10-05T12:30:00",
        "channel": "到店",
        "store": "测试店",
        "items": [{"name": "巨无霸", "price": 24, "qty": 1}],
        "total": 24,
    }],
    "nutrition": [{"productName": "巨无霸", "energyKcal": "500"}],
}


class CliTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.inp = os.path.join(self.dir, "orders.json")
        self.out = os.path.join(self.dir, "report.html")

    def tearDown(self):
        self.tmp.cleanup()

    def write_json(self, data, path=None):
        path = path or self.inp
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    def read_text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def run_main(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()


class TestGenerateGuards(CliTestBase):
    def test_empty_input_does_not_overwrite_existing_report(self):
        self.write_json({"orders": []})
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD-REPORT")
        with self.assertRaises(cli.ReportError):
            cli.generate(self.inp, self.out, quiet=True)
        with open(self.out, encoding="utf-8") as f:
            self.assertEqual(f.read(), "OLD-REPORT")
        self.assertFalse(any(n.endswith(".tmp") for n in os.listdir(self.dir)))

    def test_empty_input_allows_new_file_or_explicit_flag(self):
        self.write_json({"orders": []})
        path, summary = cli.generate(self.inp, self.out, quiet=True)
        self.assertTrue(summary["empty"])
        self.assertIn('data-scene="empty"', self.read_text(path))
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD-REPORT")
        cli.generate(self.inp, self.out, quiet=True, allow_empty=True)
        self.assertIn('data-scene="empty"', self.read_text(self.out))

    def test_bad_orders_are_rejected_not_treated_as_empty(self):
        self.write_json({"orders": [{"order_id": "X", "datetime": "垃圾时间",
                                     "items": [{"name": "巨无霸", "price": 24, "qty": 1}]}]})
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD-REPORT")
        with self.assertRaises(cli.ReportError):
            cli.generate(self.inp, self.out, quiet=True)
        self.assertEqual(self.read_text(self.out), "OLD-REPORT")

    def test_missing_or_non_list_orders_rejected(self):
        for data in ({}, {"orders": {}}, []):
            with self.subTest(data=data):
                self.write_json(data)
                with self.assertRaises(cli.ReportError):
                    cli.generate(self.inp, self.out, quiet=True)

    def test_same_input_and_output_rejected(self):
        self.write_json(VALID_DATA)
        before = self.read_text(self.inp)
        with self.assertRaises(cli.ReportError):
            cli.generate(self.inp, self.inp, quiet=True)
        self.assertEqual(self.read_text(self.inp), before)

    def test_invalid_theme_rejected(self):
        self.write_json(VALID_DATA)
        with self.assertRaises(cli.ReportError):
            cli.generate(self.inp, self.out, theme="neon", quiet=True)

    def test_valid_generation_overwrites_atomically(self):
        self.write_json(VALID_DATA)
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD")
        path, summary = cli.generate(self.inp, self.out, quiet=True)
        self.assertFalse(summary["empty"])
        self.assertEqual(summary["orders"], 1)
        self.assertIn("</html>", self.read_text(path))
        self.assertFalse(any(n.endswith(".tmp") for n in os.listdir(self.dir)))

    def test_resolve_scenes_rejects_unknown_names(self):
        with self.assertRaises(cli.ReportError):
            cli._resolve_scenes(("cover,nope", None))
        with self.assertRaises(cli.ReportError):
            cli._resolve_scenes((None, "weekday,nope"))
        self.assertNotIn("nope", cli._resolve_scenes((None, "weekday")))


class TestCliArgs(CliTestBase):
    def test_rejects_unknown_flags_missing_values_and_extra_positionals(self):
        self.write_json(VALID_DATA)
        cases = [
            [self.inp, self.out, "--bogus"],
            [self.inp, self.out, "--theme"],
            [self.inp, self.out, "--theme", "neon"],
            [self.inp, self.out, "--theme", "--skip", "weekday"],
            [self.inp, self.out, "--only", "nope"],
            [self.inp, self.out, "--skip", "nope"],
            [self.inp, self.out, "extra"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                rc, _, err = self.run_main(argv)
                self.assertEqual(rc, 2)
                self.assertIn("[err]", err)
                self.assertFalse(os.path.exists(self.out))

    def test_empty_guard_exit_codes_and_allow_empty_flag(self):
        self.write_json({"orders": []})
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD-REPORT")
        rc, _, err = self.run_main([self.inp, self.out])
        self.assertEqual(rc, 1)
        self.assertIn("--allow-empty", err)
        self.assertEqual(self.read_text(self.out), "OLD-REPORT")
        rc, _, _ = self.run_main([self.inp, self.out, "--allow-empty"])
        self.assertEqual(rc, 0)
        self.assertIn('data-scene="empty"', self.read_text(self.out))
        new_out = os.path.join(self.dir, "new.html")
        rc, _, _ = self.run_main([self.inp, new_out])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(new_out))

    def test_bad_orders_exit_1_preserves_old_report(self):
        self.write_json({"orders": [{"datetime": "bad", "items": []}]})
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD-REPORT")
        rc, _, err = self.run_main([self.inp, self.out])
        self.assertEqual(rc, 1)
        self.assertIn("[err]", err)
        self.assertEqual(self.read_text(self.out), "OLD-REPORT")

    def test_success_with_theme_and_skip(self):
        self.write_json(VALID_DATA)
        rc, out, _ = self.run_main([self.inp, self.out, "--theme", "light",
                                    "--skip", "weekday"])
        self.assertEqual(rc, 0)
        self.assertIn("[ok]", out)
        html = self.read_text(self.out)
        self.assertIn('data-theme="light"', html)
        self.assertNotIn('data-scene="weekday"', html)

    def test_missing_input_returns_2(self):
        rc, _, err = self.run_main([os.path.join(self.dir, "nope.json"), self.out])
        self.assertEqual(rc, 2)
        self.assertIn("找不到输入文件", err)

    def test_help_returns_0(self):
        rc, out, _ = self.run_main(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("usage:", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
