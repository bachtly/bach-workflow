"""Tests for fetch.py: the page cap, and --print (one call gives the page agent everything it needs).
Run: python3 -m unittest plugins/bach/skills/web-research/scripts/test_fetch.py"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch  # noqa: E402

FETCH = os.path.join(HERE, "fetch.py")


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


HTML = ("<html><head><title>Vector DB guide</title></head><body><nav>menu</nav><main>"
        "<h1>Retrieval Augmented Generation</h1>"
        + "<p>The <strong>HNSW index</strong> keeps recall high at low latency, café — 中文 ok. </p>" * 20
        + "</main></body></html>").encode("utf-8")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(HTML)))
        self.end_headers()
        self.wfile.write(HTML)

    def log_message(self, *a):
        pass


def run(*args):
    env = dict(os.environ, PYTHONIOENCODING="")  # exercise the script's own stdout setup
    p = subprocess.run([sys.executable, FETCH, *args], capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8").replace("\r\n", "\n")


class FetchPrintTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/guide"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.run_dir = tempfile.mkdtemp()

    def test_curl_print_includes_terms_and_page(self):
        code, out = run(self.run_dir, "r1q01-01", self.url, "--print")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        meta = json.loads(lines[0])  # first line stays the JSON status
        self.assertEqual(meta["status"], "ok")
        self.assertIn("=== L1 terms (", out)
        self.assertIn("HNSW index", out)
        self.assertIn("=== page pages/r1q01-01.md", out)
        self.assertIn("café — 中文 ok", out)
        self.assertEqual(lines[-1], "=== end of page ===")
        with open(os.path.join(self.run_dir, "pages", "r1q01-01.md"), encoding="utf-8") as f:
            self.assertIn(f.read().strip(), out)

    def test_without_print_output_is_one_json_line(self):
        code, out = run(self.run_dir, "r1q01-01", self.url)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.strip().splitlines()), 1)

    def test_from_file_print_gives_terms_only(self):
        os.makedirs(os.path.join(self.run_dir, "pages"))
        with open(os.path.join(self.run_dir, "pages", "r1q01-02.md"), "w", encoding="utf-8") as f:
            f.write("# **Vector Search**\n\n" + "The HNSW graph is fast. " * 30)
        code, out = run(self.run_dir, "r1q01-02", "https://example.com/x", "--from-file", "--print")
        self.assertEqual(code, 0, out)
        self.assertIn("=== L1 terms (", out)
        self.assertNotIn("=== page", out)

    def test_failure_prints_no_page(self):
        code, out = run(self.run_dir, "r1q01-03", "http://127.0.0.1:1/nothing", "--print")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out.strip())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
