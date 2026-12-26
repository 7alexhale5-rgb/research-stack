import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import explore  # noqa: E402

BOARD = {"title": "Shared Task Boards", "tags": ["kanban"], "summary": "Move cards between columns.",
         "about": "Made for an invoice team.", "url": "https://claude.ai/artifact/HB8Lj4rmAnzNZhMCkiKWX3",
         "format": "artifact", "author": "a", "type": "app"}
OLD = dict(BOARD, title="Tide Clock", tags=[], summary="Shows the tide.", about="", format="public",
           url="https://claude.ai/public/artifacts/0e6f226e-70b0-418d-a03c-77ba65e4ba14")
FACTS = {"generated_on": "2026-12-21", "artifacts": [BOARD, OLD]}


class Search(unittest.TestCase):
    def titles(self, q):
        return [r[3]["title"] for r in explore.search(FACTS["artifacts"], q)]

    def test_finds_by_title_tag_and_plural(self):
        self.assertEqual(self.titles("kanban board"), ["Shared Task Boards"])
        self.assertEqual(self.titles("tides"), ["Tide Clock"])

    def test_no_match_is_empty_not_a_weak_guess(self):
        self.assertEqual(self.titles("payroll tax filing"), [])
        self.assertEqual(self.titles("board for payroll tax"), [])

    def test_a_word_only_in_the_long_text_is_not_a_match(self):
        self.assertEqual(self.titles("invoice"), [])

    def test_only_filler_words_is_an_error(self):
        with self.assertRaises(ValueError):
            explore.search(FACTS["artifacts"], "an app for my page")


class Links(unittest.TestCase):
    WANT = "https://82fc2e04-3514-442e-9986-3b7a8f177ee2.frame.claudeusercontent.com/_f/current/"

    def test_short_and_long_ids_give_the_same_address(self):
        self.assertEqual(explore.frame_url(BOARD["url"]), self.WANT)
        self.assertEqual(
            explore.frame_url("https://claude.ai/artifact/82fc2e04-3514-442e-9986-3b7a8f177ee2"), self.WANT)

    def test_old_style_has_no_source_address(self):
        self.assertIsNone(explore.frame_url(OLD["url"]))

    def test_other_hosts_and_bad_ids_are_refused(self):
        for bad in ("https://claude.ai.evil.com/artifact/HB8Lj4rmAnzNZhMCkiKWX3",
                    "http://claude.ai/artifact/HB8Lj4rmAnzNZhMCkiKWX3",
                    "https://claude.ai@evil.example/artifact/HB8Lj4rmAnzNZhMCkiKWX3",
                    "https://claude.ai/artifact/evil.com%2F", "https://claude.ai/artifact/0OIl0OIl0OIl0OIl0",
                    "https://claude.ai/artifact/" + "z" * 22, "file:///etc/passwd"):
            with self.assertRaises(ValueError, msg=bad):
                explore.frame_url(bad)

    def test_redirect_stays_on_the_host(self):
        req = urllib.request.Request("https://a.example/x")
        go = lambda url: explore.SameHost().redirect_request(req, None, 302, "", {}, url)
        self.assertEqual(go("https://a.example/y").full_url, "https://a.example/y")
        for bad in ("https://b.example/y", "http://a.example/y", "https://a.example:8443/y"):
            self.assertIsNone(go(bad), bad)


class Output(unittest.TestCase):
    def test_stranger_text_cannot_add_lines_or_control_codes(self):
        self.assertEqual(explore.clean("a\nEXIT\x1b[2J\u202eb"), "a EXIT [2J b")

    def test_describe_reports_licence_and_scripts(self):
        d = explore.describe('<title>T</title><script src="https://x/y.js"></script><!-- MIT License -->')
        self.assertEqual((d["title"], d["scripts"]), ("T", ["https://x/y.js"]))
        self.assertIn("MIT License", d["licence_words"])
        self.assertEqual(explore.describe("<p>limit</p>")["licence_words"], "")


class Commands(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.cache = os.path.join(self.dir.name, "c", "facts.json")
        self.real = (explore.cache_path, explore.fetch)
        explore.cache_path = lambda: self.cache
        self.addCleanup(lambda: [setattr(explore, n, v) for n, v in zip(("cache_path", "fetch"), self.real)])

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explore.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def down(self, *_):
        raise OSError("down")

    def test_cache_used_then_stale_copy_named_when_site_is_down(self):
        body = json.dumps(FACTS).encode()
        facts, note = explore.load_facts(get=lambda *_: body)
        self.assertEqual((len(facts["artifacts"]), note), (2, ""))
        self.assertEqual(explore.load_facts(get=self.down)[1], "")
        later = os.path.getmtime(self.cache) + 3 * explore.CACHE_SECONDS
        self.assertIn("72 hours old", explore.load_facts(get=self.down, now=later)[1])

    def test_a_broken_answer_never_replaces_the_good_copy(self):
        explore.load_facts(get=lambda *_: json.dumps(FACTS).encode())
        facts, note = explore.load_facts(refresh=True, get=lambda *_: b"<html>")
        self.assertEqual(len(facts["artifacts"]), 2)
        self.assertIn("not reachable", note)

    def test_exit_codes(self):
        explore.fetch = self.down
        self.assertEqual(self.run_cli("search", "kanban")[0], 1)
        explore.load_facts(get=lambda *_: json.dumps(FACTS).encode())
        code, text = self.run_cli("search", "kanban")
        self.assertEqual(code, 0)
        self.assertIn("[EXPLORE:Shared Task Boards]", text)
        code, text = self.run_cli("search", "payroll")
        self.assertEqual(code, 3)
        self.assertIn("NOTHING FITS", text)
        self.assertEqual(self.run_cli("open", OLD["url"], "--out", self.cache + ".x")[0], 4)

    def test_open_saves_once_and_never_overwrites(self):
        explore.fetch = lambda *_: b"<title>Board</title>"
        out = os.path.join(self.dir.name, "page.txt")
        self.assertEqual(self.run_cli("open", BOARD["url"], "--out", out)[0], 0)
        self.assertEqual(self.run_cli("open", BOARD["url"], "--out", out)[0], 1)


if __name__ == "__main__":
    unittest.main()
