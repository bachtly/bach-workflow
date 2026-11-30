"""Tests for fetch.py --print (one call gives the page agent everything it needs).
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
FETCH = os.path.join(HERE, "fetch.py")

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
