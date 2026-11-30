"""Tests for fetch.py: the page cap, --print and --batch (one call gives the page agent everything it needs).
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


HITS = []


def big_html(n):
    return ("<html><head><title>Big %d</title></head><body><main>" % n
            + "<p>Paragraph about vector search and HNSW. </p>" * n + "</main></body></html>").encode("utf-8")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        HITS.append(self.path)
        if self.path.startswith("/fail"):
            self.send_response(503)
            self.end_headers()
            return
        body = big_html(int(self.path.split("/")[-1])) if self.path.startswith("/big/") else HTML
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def run(*args):
    env = dict(os.environ, PYTHONIOENCODING="")  # exercise the script's own stdout setup
    p = subprocess.run([sys.executable, FETCH, *args], capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8").replace("\r\n", "\n")


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/guide"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()


class FetchPrintTest(ServerTest):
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


class SplitPartsTest(unittest.TestCase):
    def test_parts_rejoin_and_fit(self):
        text = "\n".join(("café 中文 " * 50) if i % 7 else "x" * 50_000 for i in range(60))
        parts = fetch.split_parts(text, 2_000)
        self.assertEqual("".join(parts).replace("\n", ""), text.replace("\n", ""))
        self.assertTrue(all(len(p.encode("utf-8")) <= 2_000 for p in parts))
        self.assertEqual(fetch.split_parts("short"), ["short"])


class PlanBatchTest(unittest.TestCase):
    def test_first_page_always_in_even_if_over_budget(self):
        states, used = fetch.plan_batch([("a", "ok", 0, 900), ("b", "ok", 0, 10)], 500)
        self.assertEqual(states, {"a": "printed", "b": "deferred"})
        self.assertEqual(used, 900)

    def test_fills_in_order_and_skips_what_does_not_fit(self):
        items = [("a", "ok", 0, 300), ("b", "ok", 0, 300), ("c", "ok", 0, 100), ("d", "failed", 4, 0)]
        states, used = fetch.plan_batch(items, 500)
        self.assertEqual(states, {"a": "printed", "b": "deferred", "c": "printed", "d": "failed"})
        self.assertEqual(used, 400)

    def test_fallback_reserves_context(self):
        items = [("a", "ok", 0, 130_000), ("b", "failed", 3, 0), ("c", "failed", 3, 0)]
        states, _ = fetch.plan_batch(items, 150_000)
        self.assertEqual(states, {"a": "printed", "b": "deferred", "c": "deferred"})
        states, _ = fetch.plan_batch([("b", "failed", 3, 0), ("a", "ok", 0, 100_000)], 150_000)
        self.assertEqual(states, {"b": "fallback", "a": "printed"})


class FetchBatchTest(ServerTest):
    def setUp(self):
        self.run_dir = tempfile.mkdtemp()
        with open(os.path.join(self.run_dir, "run.json"), "w") as f:
            json.dump({"budget": {"batch_chars": 30_000}}, f)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def test_budget_defers_and_rerun_uses_cache(self):
        pairs = ["r1q01-01", self.base + "/big/500", "r1q01-02", self.base + "/big/600",
                 "r1q01-03", self.base + "/fail", "r1q01-04", self.base + "/doc.pdf"]
        code, out = run(self.run_dir, "--batch", *pairs)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.strip().splitlines()), 1)  # one JSON line, no page text
        res = json.loads(out)
        self.assertEqual(res["printed"], ["r1q01-01"])          # ~22k chars: first page always goes in
        self.assertEqual(res["deferred"], ["r1q01-02", "r1q01-03"])  # page and fallback reserve do not fit
        self.assertEqual(res["failed"], ["r1q01-04"])           # PDF failure: no fallback
        self.assertEqual(res["parts"], {"r1q01-01": 2})
        # the parts, in order, are the L1 terms then the whole page, each under the inline output limit
        shown = []
        for k in (1, 2):
            code, out = run(self.run_dir, "--show", "r1q01-01", str(k))
            self.assertEqual(code, 0, out)
            self.assertLess(len(out.encode("utf-8")), fetch.PART_BYTES + 200)
            lines = out.splitlines()
            self.assertEqual(lines[0], f"=== r1q01-01 part {k}/2 ===")
            self.assertEqual(lines[-1], f"=== end of r1q01-01 part {k}/2 ===")
            shown.append("\n".join(lines[1:-1]))
        self.assertTrue(shown[0].startswith("=== L1 terms ("))
        with open(os.path.join(self.run_dir, "pages", "r1q01-01.md"), encoding="utf-8") as f:
            self.assertTrue("\n".join(shown).endswith(f.read()))
        # the next batch starts with the deferred pages; the fetched one is not downloaded again
        HITS.clear()
        code, out = run(self.run_dir, "--batch", "r1q01-02", self.base + "/big/600",
                        "r1q01-03", self.base + "/fail")
        res = json.loads(out)
        self.assertEqual(res["printed"], ["r1q01-02"])
        self.assertEqual(res["deferred"], ["r1q01-03"])
        self.assertNotIn("/big/600", HITS)
        code, out = run(self.run_dir, "--batch", "r1q01-03", self.base + "/fail")
        res = json.loads(out)
        self.assertEqual(res["fallback"], ["r1q01-03"])
        self.assertEqual(res["reasons"], {"r1q01-03": "http 503"})

    def test_budget_counts_capped_pages(self):
        with open(os.path.join(self.run_dir, "run.json"), "w") as f:
            json.dump({"budget": {"batch_chars": 30_000, "page_chars": 8_000}}, f)
        code, out = run(self.run_dir, "--batch", "r1q01-01", self.base + "/big/500",
                        "r1q01-02", self.base + "/big/600")
        self.assertEqual(code, 0, out)
        res = json.loads(out)
        self.assertEqual(res["printed"], ["r1q01-01", "r1q01-02"])  # each capped to ~8k, both fit 30k
        self.assertLess(res["used_chars"], 2 * 8_000 + 1_000)
        meta = json.load(open(os.path.join(self.run_dir, "fetch", "r1q01-02.json")))
        self.assertTrue(meta["truncated"])
        self.assertGreater(meta["full_chars"], 8_000)

    def test_more_than_five_pages_is_refused(self):
        pairs = []
        for i in range(6):
            pairs += [f"r1q01-0{i}", self.base + "/x"]
        code, _ = run(self.run_dir, "--batch", *pairs)
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
