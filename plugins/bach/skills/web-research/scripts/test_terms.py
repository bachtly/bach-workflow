"""Tests for L1 term kinds and the logged recall metric.
Run: python3 -m unittest plugins/bach/skills/web-research/scripts/test_terms.py"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import record  # noqa: E402
import structural_terms  # noqa: E402

PAGE = """# LEVELS OF AUTONOMY FOR AI AGENTS
- Register Now
- Customer Stories
- NIST
REGISTER NOW
The paper by Kevin Feng at MIT uses an LLM API, per the Responsible Scaling Policy.
"""


class KindsTest(unittest.TestCase):
    def setUp(self):
        self.kinds = {t["term"]: t["kind"] for t in structural_terms.extract(PAGE)}

    def test_entities_in_prose(self):
        self.assertEqual(self.kinds["Kevin Feng"], "entity")
        self.assertEqual(self.kinds["Responsible Scaling Policy"], "entity")

    def test_standalone_labels_stay_ngram(self):
        self.assertEqual(self.kinds["Register Now"], "ngram")
        self.assertEqual(self.kinds["Customer Stories"], "ngram")

    def test_acronyms_skip_all_caps_lines(self):
        for t in ("LLM", "API", "MIT", "NIST"):
            self.assertEqual(self.kinds[t], "acronym")
        for t in ("LEVELS", "FOR", "AGENTS", "REGISTER", "NOW"):
            self.assertNotIn(t, self.kinds)


class RecallTest(unittest.TestCase):
    def test_only_acronyms_and_entities_count(self):
        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "notes"))
            with open(os.path.join(run, "notes", "s1.struct.json"), "w", encoding="utf-8") as f:
                json.dump({"terms": structural_terms.extract(PAGE)}, f)
            note = {"terms": [{"term": "LLM"}, {"term": "Kevin Feng"}], "claims": []}
            r, n, missing = record.recall_of(run, "s1", note)
        self.assertEqual(n, 6)  # API, LLM, MIT, NIST, Kevin Feng, Responsible Scaling Policy
        self.assertEqual(r, 0.33)
        self.assertNotIn("Register Now", missing)
        self.assertNotIn("LEVELS OF AUTONOMY FOR AI AGENTS", missing)


if __name__ == "__main__":
    unittest.main()
