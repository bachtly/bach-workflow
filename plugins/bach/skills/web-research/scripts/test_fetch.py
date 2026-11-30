"""Tests for the page cap in fetch.py. Run: python3 -m unittest plugins/bach/skills/web-research/scripts/test_fetch.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch  # noqa: E402


def para(i):
    return f"Paragraph {i} " + "lorem ipsum dolor sit amet " * 20


TABLE = "## Pricing\n\n| plan | price |\n| --- | --- |\n| pro | $20 |\n| team | $30 |"


class CapPage(unittest.TestCase):
    def test_short_page_untouched(self):
        self.assertEqual(fetch.cap_page("hello world", 100), ("hello world", False))

    def test_cuts_on_paragraph_boundary_with_marker(self):
        text = "\n\n".join(para(i) for i in range(200))
        out, cut = fetch.cap_page(text, 10_000)
        self.assertTrue(cut)
        self.assertLessEqual(len(out), 10_000 + 200)
        head, marker = out.split("\n\n[TRUNCATED:")
        self.assertTrue(text.startswith(head))
        self.assertTrue(head.endswith("amet"))  # whole paragraph, not mid-word
        self.assertIn(f"of {len(text)} chars", marker)

    def test_keeps_tables_from_cut_part(self):
        text = "\n\n".join(para(i) for i in range(200)) + "\n\n" + TABLE + "\n\n" + para(999)
        out, cut = fetch.cap_page(text, 10_000)
        self.assertTrue(cut)
        self.assertIn("1 table(s) from the cut part follow", out)
        self.assertIn(TABLE, out)
        self.assertNotIn("Paragraph 999", out)
        self.assertTrue(out.endswith("[END OF TRUNCATED PAGE]\n"))
        self.assertLessEqual(len(out), 10_000 + 200)

    def test_table_in_head_not_duplicated(self):
        text = TABLE + "\n\n" + "\n\n".join(para(i) for i in range(200))
        out, _ = fetch.cap_page(text, 10_000)
        self.assertEqual(out.count("| pro | $20 |"), 1)

    def test_oversized_tables_skipped(self):
        big = "| a | b |\n" + "| x | y |\n" * 2000
        text = "\n\n".join(para(i) for i in range(200)) + "\n\n" + big
        out, _ = fetch.cap_page(text, 10_000)
        self.assertNotIn("table(s)", out)
        self.assertLessEqual(len(out), 10_000 + 200)


class FromFileCap(unittest.TestCase):
    def test_run_budget_override_and_meta(self):
        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "pages"))
            with open(os.path.join(run, "run.json"), "w") as f:
                json.dump({"budget": {"page_chars": 5000}}, f)
            text = "\n\n".join(para(i) for i in range(100))
            with open(os.path.join(run, "pages", "r1q01-01.md"), "w") as f:
                f.write(text)
            r = subprocess.run([sys.executable, os.path.join(HERE, "fetch.py"), run, "r1q01-01",
                                "https://example.com/a", "--from-file"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            meta = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertTrue(meta["truncated"])
            self.assertEqual(meta["full_chars"], len(text))
            with open(os.path.join(run, "pages", "r1q01-01.md")) as f:
                page = f.read()
            self.assertIn("[TRUNCATED:", page)
            self.assertLessEqual(len(page), 5200)


if __name__ == "__main__":
    unittest.main()
