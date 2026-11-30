"""Tests for record.py --check error output.
Run: python3 -m unittest plugins/bach/skills/web-research/scripts/test_record.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = os.path.join(HERE, "record.py")


def check(run_dir, rel):
    env = dict(os.environ, PYTHONIOENCODING="")  # exercise the script's own stdout setup
    p = subprocess.run([sys.executable, RECORD, run_dir, "--check", rel], capture_output=True, env=env)
    return p.returncode, json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.run_dir, "notes"))

    def write(self, name, text):
        with open(os.path.join(self.run_dir, "notes", name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_bad_json_names_the_spot(self):
        self.write("r1q01-01.json", '{"sid": "r1q01-01", "url": "u", "terms": [{"term": "a"} {"term": "b"}]}')
        code, out = check(self.run_dir, "notes/r1q01-01.json")
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", out["error"])
        self.assertIn("line 1 column", out["error"])
        self.assertIn('{"term": "b"}', out["near"])

    def test_missing_file(self):
        code, out = check(self.run_dir, "notes/r1q01-09.json")
        self.assertEqual(code, 2)
        self.assertIn("does not exist", out["error"])

    def test_unicode_missing_terms_print(self):
        # missing L1 terms outside the Windows ANSI code page used to crash the final print
        self.write("r1q01-02.struct.json", json.dumps({"sid": "r1q01-02", "terms": [
            {"term": "zero​width", "kind": "entity"}, {"term": "café 中文", "kind": "entity"}]}))
        self.write("r1q01-02.json", json.dumps({"sid": "r1q01-02", "url": "u", "terms": [], "claims": []}))
        code, out = check(self.run_dir, "notes/r1q01-02.json")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["recall"], 0.0)
        self.assertIn("café 中文", out["missing"])


if __name__ == "__main__":
    unittest.main()
