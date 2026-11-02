"""End-to-end tests for scripts/automation/fetch_papers.py against a scratch research root.

load_config, the harvest, Google Scholar, the clocks and the Sunday check are replaced,
so nothing touches the network or the real vault.
"""

import io
import itertools
import json
import unittest
from contextlib import contextmanager, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import requests
import serpapi

from tests.support import fixture  # noqa: F401  (puts scripts/automation on sys.path)

import arxiv_harvest as ah
import fetch_papers as fp

AS_OF = date(2026, 9, 14)
SUNDAY = datetime(2026, 9, 13, 6, 0)   # local clock start; 06:00 keeps every tick on the same date
SCHOLAR_URL_WITH_KEY = "https://serpapi.com/search?q=x&api_key=SECRET123"


def scholar_result(url, title=None):
    return {"title": title or url, "link": url, "snippet": "s",
            "publication_info": {"summary": "A Author - Journal, 2026", "authors": [{"name": "A Author"}]}}


def serpapi_error(status, body, reason):
    """A real serpapi.HTTPError, built offline the way the client builds one."""
    response = requests.Response()
    response.status_code = status
    response._content = body
    return serpapi.HTTPError(requests.exceptions.HTTPError(
        f"{status} Client Error: {reason} for url: {SCHOLAR_URL_WITH_KEY}", response=response))
PAGE1 = ah.parse_page(fixture("arxiv_raw_page1.xml"))[0]   # new cs.HC/cs.CY paper, replaced paper, old cs.AI paper
PAGE2 = ah.parse_page(fixture("arxiv_raw_page2.xml"))[0]   # new cs.HC/cs.AI paper about AI agents
KEYWORDS = """## Care
categories: cs.HC
- "informal support"

## Agents
mode: claude
categories: cs.HC, cs.AI
looking for: human-agent interaction

## Both
mode: both
categories: cs.HC
- "aging in place"

## Everything
- "Bayesian prediction"
"""


class FetchPapersTests(unittest.TestCase):
    def setUp(self):
        self._quiet = redirect_stdout(io.StringIO())
        self._quiet.__enter__()
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".research-data").mkdir()
        (self.root / "daily-digests").mkdir()
        self.config = {
            "serpapi": {"api_key": "k"},
            "google_scholar": {"max_results": 5, "search_days": 7},
            "paths": {"research_root": str(self.root), "daily_digests": "daily-digests", "data": ".research-data"},
            "links": {"format": "obsidian"},
            "filter": {"relevance_criteria": "product work", "relevant_topics": ["ux"], "irrelevant_topics": ["medicine"]},
        }
        self.write_keywords(KEYWORDS)

    def tearDown(self):
        self.tmp.cleanup()
        self._quiet.__exit__(None, None, None)

    def write_keywords(self, text):
        (self.root / ".research-data" / "keywords.md").write_text(text)

    @contextmanager
    def running(self, records=None, harvest_error=None, sunday=False, scholar=None, now=SUNDAY):
        """Run with the harvest, Scholar and both clocks replaced. `scholar` stands in for
        search_scholar_query(client, query, num, year). The local clock starts at `now` and
        ticks a second per call, as real searches are seconds apart; `sunday` alone decides
        whether Scholar runs."""
        def fake_harvest(from_date, until_date=None, session=None, sleep=None):
            self.harvest_from = from_date
            if harvest_error:
                raise ah.HarvestError(harvest_error)
            return list(records or [])
        ticks = itertools.count()
        with mock.patch.object(fp, "load_config", return_value=self.config), \
             mock.patch.object(fp, "harvest", side_effect=fake_harvest), \
             mock.patch.object(fp, "utc_today", return_value=AS_OF), \
             mock.patch.object(fp, "local_now", side_effect=lambda: now + timedelta(seconds=next(ticks))), \
             mock.patch.object(fp, "today_is_sunday", return_value=sunday), \
             mock.patch.object(fp, "search_scholar_query", side_effect=scholar or (lambda *a, **k: [])) as scholar_mock, \
             mock.patch.object(fp, "setup_logging", return_value=mock.Mock()):
            yield scholar_mock

    def digest(self):
        files = list((self.root / "daily-digests").glob("*.md"))
        self.assertEqual(len(files), 1)
        return files[0].read_text()

    def digest_on(self, when):
        return (self.root / "daily-digests" / f"{when:%Y-%m-%d}.md").read_text()

    def scholar_history(self):
        path = self.root / ".research-data" / ".scholar_queries.json"
        return json.loads(path.read_text())["queries"] if path.exists() else None

    def searched(self, scholar_mock):
        return [c.args[1] for c in scholar_mock.call_args_list]

    def scholar_topic(self, count, name="Q"):
        """One keyword-mode topic with keywords k1..k<count>."""
        self.write_keywords(f"## {name}\n" + "".join(f"- k{i}\n" for i in range(1, count + 1)))

    def candidates(self):
        files = list((self.root / ".research-data" / "claude-candidates").glob("*.json"))
        return json.loads(files[0].read_text()) if files else None

    def seen(self):
        path = self.root / ".research-data" / ".seen_arxiv_papers.json"
        return set(json.loads(path.read_text())["urls"]) if path.exists() else set()

    def test_normal_day_routes_papers_by_mode_and_category(self):
        with self.running(records=PAGE1 + PAGE2):
            self.assertEqual(fp.main([]), 0)
        text = self.digest()
        self.assertIn("\n## Care\n\n### \"The Only Thing Certain", text, "keyword match in cs.HC")
        self.assertIn("\n## Agents\n\n_1 paper awaits Claude review.", text)
        self.assertIn("\n## Both\n\n_1 paper awaits Claude review.", text,
                      "the care paper was claimed by Care's keyword; the agents paper is eligible for Both too")
        self.assertNotIn("## Everything", text, "the 2013 paper is not new, so no match")
        self.assertNotIn("A Replaced Paper", text)
        candidates = self.candidates()
        self.assertEqual([t["name"] for t in candidates["topics"]], ["Agents", "Both"])
        self.assertEqual(candidates["topics"][0]["looking_for"], "human-agent interaction")
        self.assertEqual(candidates["topics"][1]["keywords"], ['"aging in place"'])
        self.assertEqual(candidates["exclude"], ["medicine"])
        self.assertEqual(candidates["papers"], [{"id": "2609.13136", "topics": ["Agents", "Both"]}],
                         "one entry per paper, listing every Claude topic it is eligible for")
        self.assertEqual(self.seen(), {"http://arxiv.org/abs/2609.12070v1", "http://arxiv.org/abs/2609.13136v1"})
        state = json.loads((self.root / ".research-data" / ".arxiv_harvest_state.json").read_text())
        self.assertEqual(state["last_datestamp"], "2026-09-14")
        self.assertEqual(self.harvest_from, AS_OF.replace(day=13), "first run harvests from yesterday")

    def test_looking_for_falls_back_to_filter_criteria(self):
        self.write_keywords("## Agents\nmode: claude\ncategories: cs.HC\n")
        with self.running(records=PAGE2):
            fp.main([])
        brief = self.candidates()["topics"][0]["looking_for"]
        self.assertIn('topic "Agents"', brief)
        self.assertIn("product work", brief)
        self.assertIn("Relevant topics: ux.", brief)

    def test_harvest_failure_writes_a_note_and_keeps_state(self):
        with self.running(harvest_error="HTTP 503 after 3 retries"):
            fp.main([])
        text = self.digest()
        self.assertIn("> **Note:** arXiv harvest failed (HTTP 503 after 3 retries). The next run will catch up from 2026-09-13.", text)
        self.assertIn("**No papers today.** arXiv could not be harvested", text)
        self.assertFalse((self.root / ".research-data" / ".arxiv_harvest_state.json").exists())
        self.assertIsNone(self.candidates())

    def test_second_run_does_not_repeat_papers(self):
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        for path in list((self.root / "daily-digests").glob("*.md")) + list((self.root / ".research-data" / "claude-candidates").glob("*.json")):
            path.unlink()
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        text = self.digest()
        self.assertIn("**No papers today.** The harvest found 0 new arXiv papers", text)
        self.assertEqual(self.harvest_from, AS_OF, "second run starts at the last datestamp")

    def test_same_day_rerun_refuses_to_clobber_a_digest_with_papers(self):
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        before = self.digest()
        with self.running(records=PAGE1 + PAGE2):
            code = fp.main([])
        self.assertEqual(code, 1)
        self.assertEqual(self.digest(), before, "digest untouched")
        self.assertEqual(self.candidates()["papers"][0]["id"], "2609.13136", "candidates untouched")

    def test_forced_rerun_carries_unprocessed_candidates(self):
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        with self.running(records=PAGE1 + PAGE2):
            code = fp.main(["--force"])
        self.assertEqual(code, 0)
        text = self.digest()
        self.assertIn("\n## Agents\n\n_1 paper awaits Claude review.", text, "pending line re-emitted from the carried ids")
        self.assertIn("\n## Both\n\n_1 paper awaits Claude review.", text)
        self.assertNotIn("No papers today", text)
        self.assertEqual(self.candidates()["papers"], [{"id": "2609.13136", "topics": ["Agents", "Both"]}])

    def test_processed_candidates_are_not_carried(self):
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        data = json.loads(self.candidates_path().read_text())
        data["processed_at"] = "2026-09-14T15:00:00+00:00"
        self.candidates_path().write_text(json.dumps(data))
        with self.running(records=PAGE1 + PAGE2):
            fp.main(["--force"])
        self.assertNotIn("await Claude review", self.digest())

    def test_claude_topics_sharing_a_category_all_see_the_paper(self):
        self.write_keywords("## A\nmode: claude\ncategories: cs.HC\n\n## B\nmode: claude\ncategories: cs.CY, cs.AI\n\n## C\nmode: claude\ncategories: econ.GN\n")
        with self.running(records=PAGE1 + PAGE2):
            fp.main([])
        papers = {p["id"]: p["topics"] for p in self.candidates()["papers"]}
        self.assertEqual(papers, {"2609.12070": ["A", "B"], "2609.13136": ["A", "B"]},
                         "no topic claims a candidate; C has no eligible paper")
        text = self.digest()
        self.assertIn("\n## A\n\n_2 papers await Claude review.", text)
        self.assertIn("\n## B\n\n_2 papers await Claude review.", text)
        self.assertNotIn("## C", text)

    def test_prune_candidates_removes_only_old_dated_files(self):
        cdir = self.root / ".research-data" / "claude-candidates"
        cdir.mkdir()
        for name in ("2026-09-01.json", "2026-09-13.json", "notes.json"):
            (cdir / name).write_text("{}")
        fp.prune_candidates(self.config, AS_OF)
        self.assertEqual(sorted(p.name for p in cdir.glob("*.json")), ["2026-09-13.json", "notes.json"])

    def test_scholar_error_never_logs_the_api_key(self):
        def failing(*a, **k):
            raise RuntimeError("401 Client Error for url: https://serpapi.com/search?q=x&api_key=SECRET123&num=5")
        out = io.StringIO()
        with self.running(records=[], sunday=True, scholar=failing):
            with mock.patch.object(fp, "print", create=True):
                pass
            with redirect_stdout(out):
                fp.main([])
        self.assertNotIn("SECRET123", out.getvalue())
        self.assertIn("api_key=***", out.getvalue())
        self.assertIn("Google Scholar failed for 3 queries; see fetch_papers.log.", self.digest())

    def candidates_path(self):
        return next((self.root / ".research-data" / "claude-candidates").glob("*.json"))

    def test_catch_up_is_capped_with_a_note(self):
        store = ah.HarvestStore(self.root / ".research-data")
        store.set_last_datestamp(date(2026, 8, 1))
        with self.running(records=[]):
            fp.main([])
        self.assertEqual(self.harvest_from, date(2026, 8, 31))
        self.assertIn("arXiv catch-up was capped: last harvest was 2026-08-01; catching up from 2026-08-31 only.", self.digest())

    def test_unsupported_keyword_is_reported_not_swallowed(self):
        self.write_keywords('## Care\n- cat:cs.HC AND support\n- "informal support"\n')
        with self.running(records=PAGE1):
            fp.main([])
        text = self.digest()
        self.assertIn("Some keywords use syntax the matcher does not support and were skipped: topic \"Care\", keyword 'cat:cs.HC AND support': field prefix", text)
        self.assertIn("### \"The Only Thing Certain", text, "the good keyword still ran")

    def test_sunday_runs_scholar_by_keyword_and_skips_keywordless_topics(self):
        scholar = lambda client, query, num, year: [scholar_result(f"https://example.org/{query}", title=f"S:{query}")]
        with self.running(records=[], sunday=True, scholar=scholar) as scholar_mock:
            fp.main([])
        text = self.digest()
        self.assertEqual(self.searched(scholar_mock), ['"informal support"', '"aging in place"', '"Bayesian prediction"'],
                         "Care, Both and Everything have keywords; Agents does not")
        self.assertIn("\n## Agents\n\n_Google Scholar skipped for this topic: no keywords_\n", text)
        self.assertIn('### S:"informal support"', text)
        self.assertEqual(scholar_mock.call_args.args[2:], (5, 2026), "max_results from the config; the year a week back")

    def test_weekday_never_calls_scholar(self):
        with self.running(records=PAGE2) as scholar_mock:
            fp.main([])
        self.assertEqual(scholar_mock.call_count, 0)
        self.assertNotIn("Google Scholar", self.digest())
        self.assertIsNone(self.scholar_history())

    # --- Google Scholar: budget, rotation, errors, write order ---

    def test_scholar_budget_carries_the_rest_to_next_sunday(self):
        self.scholar_topic(3)
        self.config["google_scholar"]["searches_per_sunday"] = 2
        with self.running(records=[], sunday=True) as scholar_mock:
            fp.main([])
        self.assertEqual(self.searched(scholar_mock), ["k1", "k2"])
        self.assertEqual(sorted(self.scholar_history()), ["k1", "k2"])
        self.assertIn("_1 of this topic's Google Scholar keywords wait for next Sunday (weekly budget of 2)._", self.digest())
        with self.running(records=[], sunday=True, now=SUNDAY + timedelta(days=7)) as scholar_mock:
            fp.main([])
        self.assertEqual(self.searched(scholar_mock), ["k3", "k1"], "the never-searched query first, then the oldest")

    def test_scholar_rotation_moves_the_wait_back_through_the_file(self):
        self.scholar_topic(7)
        self.config["google_scholar"]["searches_per_sunday"] = 5
        everything = {f"k{i}" for i in range(1, 8)}
        waited = []
        for week in range(4):
            with self.running(records=[], sunday=True, now=SUNDAY + timedelta(days=7 * week)) as scholar_mock:
                fp.main([])
            waited.append(sorted(everything - set(self.searched(scholar_mock))))
        self.assertEqual(waited, [["k6", "k7"], ["k4", "k5"], ["k2", "k3"], ["k1", "k7"]])

    def test_same_day_rerun_only_spends_what_the_morning_left(self):
        self.scholar_topic(3)
        self.config["google_scholar"]["searches_per_sunday"] = 2
        with self.running(records=[], sunday=True):
            fp.main([])
        out = io.StringIO()
        with self.running(records=[], sunday=True, now=SUNDAY.replace(hour=14)) as scholar_mock, redirect_stdout(out):
            fp.main(["--force"])
        self.assertEqual(scholar_mock.call_count, 0, "the day's budget of 2 is spent")
        self.assertIn("Google Scholar: searched 0 of 3 queries (budget 2), 0 papers; 2 already searched today; "
                      "1 wait for next Sunday", out.getvalue())

    def test_same_day_rerun_after_a_refusal_finishes_the_budget(self):
        self.scholar_topic(5)
        self.config["google_scholar"]["searches_per_sunday"] = 5

        def refuse_third(client, query, num, year):
            if query == "k3":
                raise serpapi_error(429, b'{"error": "Your account has run out of searches."}', "Too Many Requests")
            return []
        with self.running(records=[], sunday=True, scholar=refuse_third):
            fp.main([])
        with self.running(records=[], sunday=True, now=SUNDAY.replace(hour=14)) as scholar_mock:
            fp.main(["--force"])
        self.assertEqual(self.searched(scholar_mock), ["k3", "k4", "k5"], "the budget of 5 minus the 2 searched this morning")

    def test_a_keyword_in_two_topics_is_searched_once_under_the_first(self):
        self.write_keywords('## First\n- "shared idea"\n\n## Second\n- "shared   idea"\n- "only second"\n')
        scholar = lambda client, query, num, year: [scholar_result(f"https://example.org/{query}", title=f"S:{query}")]
        with self.running(records=[], sunday=True, scholar=scholar) as scholar_mock:
            fp.main([])
        self.assertEqual(self.searched(scholar_mock), ['"shared idea"', '"only second"'],
                         "whitespace collapses, so the repeat is recognised")
        first, second = self.digest().split("\n## Second\n")
        self.assertIn('### S:"shared idea"', first)
        self.assertIn('### S:"only second"', second)
        self.assertNotIn('S:"shared idea"', second)

    def test_scholar_refusal_stops_the_pass_and_keeps_what_was_fetched(self):
        self.scholar_topic(4)
        self.config["google_scholar"]["searches_per_sunday"] = 3

        def refuse_second(client, query, num, year):
            if query == "k2":
                raise serpapi_error(429, b'{"error": "Your account has run out of searches."}', "Too Many Requests")
            return [scholar_result(f"https://example.org/{query}")]
        out = io.StringIO()
        with self.running(records=[], sunday=True, scholar=refuse_second) as scholar_mock, redirect_stdout(out):
            fp.main([])
        self.assertEqual(self.searched(scholar_mock), ["k1", "k2"], "nothing after the refusal")
        text = self.digest()
        self.assertIn("### https://example.org/k1", text, "results fetched before the stop are kept")
        self.assertIn("SerpAPI refused Google Scholar searches after 1 of 3 queries (Your account has run out of searches.); "
                      "the rest go first next Sunday.", text)
        self.assertIn("_1 of this topic's Google Scholar keywords wait for next Sunday (weekly budget of 3)._", text,
                      "only k4 lost out to the budget; the stop note covers k3, which was chosen but not reached")
        self.assertEqual(sorted(self.scholar_history()), ["k1"], "k2, k3 and k4 get no timestamp, so they go first next time")
        self.assertNotIn("SECRET123", out.getvalue() + text)

    def test_a_refusal_after_a_failed_search_counts_only_the_searches_that_worked(self):
        self.scholar_topic(4)

        def fail_then_refuse(client, query, num, year):
            if query == "k2":
                raise serpapi.HTTPConnectionError(requests.exceptions.ConnectionError("connection reset"))
            if query == "k3":
                raise serpapi_error(429, b'{"error": "Your account has run out of searches."}', "Too Many Requests")
            return []
        with self.running(records=[], sunday=True, scholar=fail_then_refuse):
            fp.main([])
        text = self.digest()
        self.assertIn("SerpAPI refused Google Scholar searches after 1 of 4 queries", text, "k1 only; k2 failed")
        self.assertIn("Google Scholar failed for 1 query; see fetch_papers.log.", text)

    def test_scholar_refusal_without_a_json_body_reports_the_scrubbed_message(self):
        self.scholar_topic(2)

        def refuse(client, query, num, year):
            raise serpapi_error(429, b"not json", "Too Many Requests")
        out = io.StringIO()
        with self.running(records=[], sunday=True, scholar=refuse), redirect_stdout(out):
            fp.main([])
        text = self.digest()
        self.assertIn("SerpAPI refused Google Scholar searches after 0 of 2 queries (429 Client Error: Too Many Requests "
                      "for url: https://serpapi.com/search?q=x&api_key=***)", text)
        self.assertNotIn("SECRET123", out.getvalue() + text)

    def test_a_rejected_key_stops_the_pass_after_one_search(self):
        self.scholar_topic(3)

        def unauthorized(client, query, num, year):
            raise serpapi_error(401, b'{"error": "Invalid API key."}', "Unauthorized")
        with self.running(records=[], sunday=True, scholar=unauthorized) as scholar_mock:
            fp.main([])
        self.assertEqual(scholar_mock.call_count, 1)
        self.assertIn("SerpAPI refused Google Scholar searches after 0 of 3 queries (Invalid API key.)", self.digest())

    def test_other_scholar_errors_skip_only_that_query(self):
        self.scholar_topic(3)

        def flaky(client, query, num, year):
            if query == "k2":
                raise serpapi.HTTPConnectionError(requests.exceptions.ConnectionError("connection reset"))
            return []
        with self.running(records=[], sunday=True, scholar=flaky) as scholar_mock:
            fp.main([])
        self.assertEqual(self.searched(scholar_mock), ["k1", "k2", "k3"], "a connection error is not a refusal")
        self.assertIn("Google Scholar failed for 1 query; see fetch_papers.log.", self.digest())
        self.assertEqual(sorted(self.scholar_history()), ["k1", "k3"], "k2 gets no timestamp")

    def assert_scholar_skipped_quietly(self):
        with self.running(harvest_error="HTTP 503", sunday=True) as scholar_mock:
            fp.main([])
        text = self.digest()
        self.assertEqual(scholar_mock.call_count, 0)
        self.assertNotIn("Google Scholar failed", text)
        self.assertNotIn("Google Scholar results are unaffected", text, "no Scholar search ran")
        self.assertIsNone(self.scholar_history())

    def test_scholar_skipped_with_an_empty_key(self):
        self.config["serpapi"]["api_key"] = ""
        self.assert_scholar_skipped_quietly()

    def test_scholar_skipped_without_a_serpapi_block(self):
        del self.config["serpapi"]
        self.assert_scholar_skipped_quietly()

    def test_scholar_skipped_when_no_topic_has_keywords(self):
        self.write_keywords("## Agents\nmode: claude\ncategories: cs.HC\nlooking for: agents\n")
        self.assert_scholar_skipped_quietly()

    def test_harvest_failure_with_a_clean_scholar_pass_says_scholar_is_unaffected(self):
        with self.running(harvest_error="HTTP 503", sunday=True):
            fp.main([])
        self.assertIn("Google Scholar results are unaffected.", self.digest())

    def test_scholar_state_is_saved_only_after_the_digest(self):
        scholar = lambda client, query, num, year: [scholar_result(f"https://example.org/{query}")]
        with self.running(records=[], sunday=True, scholar=scholar), \
             mock.patch.object(fp, "write_digest", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                fp.main([])
        self.assertFalse((self.root / ".research-data" / ".seen_scholar_papers.json").exists())
        self.assertIsNone(self.scholar_history())

    def test_deleted_keywords_drop_out_of_the_history(self):
        self.scholar_topic(2)
        with self.running(records=[], sunday=True):
            fp.main([])
        self.scholar_topic(1)
        with self.running(records=[], sunday=True, now=SUNDAY + timedelta(days=7)):
            fp.main([])
        self.assertEqual(list(self.scholar_history()), ["k1"])

    def test_a_full_page_of_new_results_is_flagged_and_seen_results_are_not_repeated(self):
        self.scholar_topic(1)
        self.config["google_scholar"]["max_results"] = 2
        scholar = lambda client, query, num, year: [scholar_result(f"https://example.org/{query}/{i}") for i in range(num)]
        out = io.StringIO()
        with self.running(records=[], sunday=True, scholar=scholar), redirect_stdout(out):
            fp.main([])
        self.assertIn("[Scholar 1/1] 'Q': k1 -> 2 returned, 2 new (all new: probably more than 2 since its last search)",
                      out.getvalue())
        out = io.StringIO()
        with self.running(records=[], sunday=True, scholar=scholar, now=SUNDAY + timedelta(days=7)), redirect_stdout(out):
            fp.main([])
        self.assertIn("[Scholar 1/1] 'Q': k1 -> 2 returned, 0 new\n", out.getvalue())
        self.assertNotIn("### https://example.org", self.digest_on(SUNDAY + timedelta(days=7)))

    def test_scholar_asks_for_20_results_unless_configured(self):
        del self.config["google_scholar"]["max_results"]
        with self.running(records=[], sunday=True) as scholar_mock:
            fp.main([])
        self.assertEqual({c.args[2] for c in scholar_mock.call_args_list}, {20})


class SearchScholarQueryTests(unittest.TestCase):
    """The one function that calls SerpAPI, which FetchPapersTests replaces."""

    def search(self, response):
        client = mock.Mock()
        client.search.return_value = response
        with mock.patch.object(fp.time, "sleep") as sleep:
            results = fp.search_scholar_query(client, '"knowledge work"', 20, 2026)
        sleep.assert_called_once_with(fp.SCHOLAR_PAUSE_SECONDS)
        return client, results

    def test_sends_the_google_scholar_search_settings(self):
        client, results = self.search({"organic_results": [scholar_result("https://example.org/a")]})
        client.search.assert_called_once_with(
            {"engine": "google_scholar", "q": '"knowledge work"', "num": 20, "as_ylo": 2026, "scisbd": 1})
        self.assertEqual([r["link"] for r in results], ["https://example.org/a"])

    def test_a_query_with_no_results_returns_an_empty_list(self):
        _, results = self.search({"error": "Google hasn't returned any results for this query."})
        self.assertEqual(results, [])
        _, results = self.search({"organic_results": None})
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
