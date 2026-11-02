#!/usr/bin/env python3
"""
Fetch papers from arXiv and Google Scholar and write the daily digest.

arXiv: one OAI-PMH harvest of everything new since the last run (see arxiv_harvest.py),
then per-topic matching. A topic in keyword mode gets whole-word keyword matches; a topic
in Claude mode gets its new papers recorded as candidates for the Claude review that
/generate-research-digest runs; "both" does both.

Google Scholar runs on Sundays: one search per unique keyword across all topics, at most
`searches_per_sunday` a day (SerpAPI's free tier is 250 a month). When there are more
keywords than that, the ones searched longest ago go first and the rest wait a week.
"""

import argparse
import json
import logging
import re
import sys
import time
import warnings
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import serpapi

from arxiv_harvest import HarvestError, HarvestStore, harvest, utc_today
from config import data_dir as config_data_dir, load_config, scholar_settings
from digest import TopicSection, has_content, paper_entry, write_digest
from keyword_match import QueryError, parse as parse_keyword
from topics import load_topics, scholar_queries

CANDIDATES_DIR = "claude-candidates"
CANDIDATES_KEEP_DAYS = 7
SCHOLAR_HISTORY_FILE = ".scholar_queries.json"
SCHOLAR_STOP_CODES = (401, 429)   # bad key, or out of searches: no later search can succeed
SCHOLAR_PAUSE_SECONDS = 2
SCHOLAR_TIMEOUT_SECONDS = 30


def setup_logging():
    """Send log lines and captured warnings to stdout.

    The crontab entry redirects stdout and stderr into fetch_papers.log, so the
    script must not also write to that file itself or every line lands twice.
    urllib3 is held at WARNING so its per-request chatter stays out of the log.
    """
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=[logging.StreamHandler(sys.stdout)]
    )
    logging.getLogger('urllib3').setLevel(logging.WARNING)

    logging.captureWarnings(True)

    def warning_handler(message, category, filename, lineno, file=None, line=None):
        logging.warning(f"{category.__name__}: {message} ({filename}:{lineno})")

    warnings.showwarning = warning_handler

    return logging.getLogger(__name__)


def load_seen_arxiv_papers(config):
    """Load previously seen arXiv papers from tracking file"""
    tracking_file = config_data_dir(config) / ".seen_arxiv_papers.json"

    if tracking_file.exists():
        with open(tracking_file, 'r') as f:
            data = json.load(f)
            return set(data.get('urls', []))
    return set()


def save_seen_arxiv_papers(config, seen_urls):
    """Save seen arXiv papers to tracking file"""
    tracking_file = config_data_dir(config) / ".seen_arxiv_papers.json"

    with open(tracking_file, 'w') as f:
        json.dump({
            'urls': list(seen_urls),
            'last_updated': datetime.now().isoformat()
        }, f, indent=2)


def load_seen_papers(config):
    """Load previously seen Google Scholar papers from tracking file"""
    tracking_file = config_data_dir(config) / ".seen_scholar_papers.json"

    if tracking_file.exists():
        with open(tracking_file, 'r') as f:
            data = json.load(f)
            return set(data.get('urls', []))
    return set()


def save_seen_papers(config, seen_urls):
    """Save seen Google Scholar papers to tracking file"""
    tracking_file = config_data_dir(config) / ".seen_scholar_papers.json"

    with open(tracking_file, 'w') as f:
        json.dump({
            'urls': list(seen_urls),
            'last_updated': datetime.now().isoformat()
        }, f, indent=2)


def load_scholar_history(config):
    """{query text: datetime of its last successful Google Scholar search}."""
    path = config_data_dir(config) / SCHOLAR_HISTORY_FILE
    if not path.exists():
        return {}
    try:
        stored = json.loads(path.read_text()).get("queries", {})
    except (ValueError, AttributeError) as e:
        logging.getLogger(__name__).warning("Scholar history %s unreadable (%s); every query counts as never searched", path, e)
        return {}
    history = {}
    for query, stamp in stored.items():
        try:
            history[query] = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
    return history


def save_scholar_history(config, history, current_queries):
    """Write the history for the queries keywords.md still has; deleted or rewritten ones drop out."""
    tracking_file = config_data_dir(config) / SCHOLAR_HISTORY_FILE

    with open(tracking_file, 'w') as f:
        json.dump({
            'queries': {q: history[q].isoformat() for q in current_queries if q in history},
            'last_updated': datetime.now().isoformat()
        }, f, indent=2)


def choose_scholar_queries(queries, history, budget, today):
    """(chosen, waiting, searched_today) for this run.

    `queries` is scholar_queries() output. The budget counts searches per calendar day, so
    a rerun on the same Sunday only gets what the earlier run left, and never repeats a query
    already searched today. The rest go oldest search first, never-searched ones before all
    of them; file order breaks ties. Timestamps within a run increase (each search pauses
    first), so the queries that waited move back through the file week by week.
    """
    searched_today = sum(1 for stamp in history.values() if stamp.date() == today)
    remaining = [(position, query, name) for position, (query, name) in enumerate(queries)
                 if query not in history or history[query].date() != today]
    remaining.sort(key=lambda item: (history.get(item[1], datetime.min), item[0]))
    allowance = max(0, budget - searched_today)
    chosen = [(query, name) for _, query, name in remaining[:allowance]]
    waiting = [(query, name) for _, query, name in remaining[allowance:]]
    return chosen, waiting, searched_today


def search_scholar_query(client, query, num, year):
    """One Google Scholar search through SerpAPI; returns its organic results.

    Pauses first, so searches are at least SCHOLAR_PAUSE_SECONDS apart. SerpAPI answers a
    query with no results with only an `error` key, hence the default.
    """
    time.sleep(SCHOLAR_PAUSE_SECONDS)
    results = client.search({
        "engine": "google_scholar",
        "q": query,
        "num": num,
        "as_ylo": year,   # earliest year
        "scisbd": 1,      # sorted by date added, newest first
    })
    return results.get("organic_results", []) or []


def scholar_entry(result):
    """The digest's paper dict for one Google Scholar result."""
    pub_info = result.get('publication_info') or {}
    year_match = re.search(r'\b(20\d{2})\b', pub_info.get('summary', ''))
    authors = pub_info.get('authors')
    return {
        'title': result.get('title', 'No title'),
        'authors': authors[0].get('name', 'Unknown') if authors else 'Unknown',
        'year': year_match.group(1) if year_match else 'Unknown',
        'snippet': result.get('snippet', ''),
        'url': result.get('link', ''),
        'citations': result.get('inline_links', {}).get('cited_by', {}).get('total', 0),
        'source': 'Google Scholar'
    }


@dataclass
class ScholarRun:
    budget: int
    queries: list                                   # scholar_queries(): every unique keyword
    skipped: str = ""                               # why the pass did not run
    chosen: int = 0
    searched: int = 0                               # successful searches
    searched_today: int = 0                         # by earlier runs today
    waiting: list = field(default_factory=list)     # (query, topic) that lost out to the budget
    failures: int = 0
    stop: str = ""                                  # SerpAPI's reason, when it refused and the pass stopped
    stopped_after: int = 0                          # queries tried before the refused one
    entries: dict = field(default_factory=dict)     # topic name -> paper dicts, in keyword order
    history: dict = field(default_factory=dict)
    seen: set = field(default_factory=set)

    @property
    def ran(self):
        return not self.skipped

    @property
    def papers(self):
        return sum(len(e) for e in self.entries.values())


def run_scholar(config, topics, settings):
    """Search this Sunday's share of the topics' keywords. Writes nothing: the caller saves
    the seen URLs and the history after the digest is written."""
    run = ScholarRun(budget=settings.budget, queries=scholar_queries(topics))
    api_key = (config.get('serpapi') or {}).get('api_key')
    if not api_key:
        run.skipped = "no SerpAPI key in config.yaml"
    elif not run.queries:
        run.skipped = "no topic has keywords"
    if run.skipped:
        print(f"\nGoogle Scholar skipped: {run.skipped}", flush=True)
        return run

    now = local_now()
    run.history = load_scholar_history(config)
    chosen, run.waiting, run.searched_today = choose_scholar_queries(run.queries, run.history, settings.budget, now.date())
    run.chosen = len(chosen)
    run.seen = load_seen_papers(config)
    print(f"\nGoogle Scholar: {len(chosen)} of {len(run.queries)} unique queries this run (budget {settings.budget}"
          + (f", {run.searched_today} already searched today" if run.searched_today else "")
          + f"); {len(run.waiting)} wait for next Sunday", flush=True)

    year = (now - timedelta(days=settings.search_days)).year
    client = serpapi.Client(api_key=api_key, timeout=SCHOLAR_TIMEOUT_SECONDS)
    by_query = {}
    for i, (query, topic_name) in enumerate(chosen, 1):
        label = f"  [Scholar {i}/{len(chosen)}] '{topic_name}': {query}"
        try:
            results = search_scholar_query(client, query, settings.num, year)
        except serpapi.HTTPError as e:
            if e.status_code in SCHOLAR_STOP_CODES:
                run.stop = scrub_secrets(str(e.error or e))
                run.stopped_after = i - 1
                print(f"{label} -> refused ({e.status_code}): {run.stop}. Google Scholar stops for this run.", flush=True)
                break
            run.failures += 1
            print(f"{label} -> failed: {type(e).__name__}: {scrub_secrets(str(e))}", flush=True)
            continue
        except Exception as e:
            run.failures += 1
            print(f"{label} -> failed: {type(e).__name__}: {scrub_secrets(str(e))}", flush=True)
            continue
        run.history[query] = local_now()
        run.searched += 1
        fresh = []
        for result in results:
            url = result.get('link', '')
            if url in run.seen:
                continue
            run.seen.add(url)
            fresh.append(scholar_entry(result))
        by_query[query] = fresh
        full = len(results) >= settings.num and len(fresh) == len(results)
        print(f"{label} -> {len(results)} returned, {len(fresh)} new"
              + (f" (all new: probably more than {settings.num} since its last search)" if full else ""), flush=True)

    for query, topic_name in run.queries:
        if query in by_query:
            run.entries.setdefault(topic_name, []).extend(by_query[query])
    return run


def save_scholar_run(config, run):
    if run.ran:
        save_seen_papers(config, run.seen)
        save_scholar_history(config, run.history, [query for query, _ in run.queries])


def local_now():
    return datetime.now()


def today_is_sunday():
    return local_now().weekday() == 6


def scrub_secrets(message):
    """Hide an API key that a library error message may carry in a URL."""
    return re.sub(r'api_key=[^&\s]+', 'api_key=***', message)


def compile_keywords(topic):
    """Parse a topic's keywords. Returns (queries, problems); problems are strings
    naming the topic and the keyword, for the log and the digest note."""
    queries, problems = [], []
    for keyword in topic.keywords:
        try:
            queries.append(parse_keyword(keyword))
        except QueryError as e:
            problems.append(f'topic "{topic.name}", keyword {keyword!r}: {e}')
    return queries, problems


def keyword_matches(topic, new_papers, queries, excluded_urls):
    """(pool, matched): the topic's new papers by category, and those a keyword matches."""
    pool = [p for p in new_papers if p.in_categories(topic.categories) and p.url not in excluded_urls]
    matched = [p for p in pool if topic.uses_keywords and any(q.matches(p) for q in queries)]
    return pool, matched


def claude_pool(new_papers, claude_topics, excluded_urls):
    """[(paper, [eligible topic names])]: every unclaimed new paper that falls in the
    categories of at least one Claude-mode topic, once. Claude reads each paper once and
    may keep it under any topic it is eligible for."""
    candidates = []
    for paper in new_papers:
        if paper.url in excluded_urls:
            continue
        eligible = [t.name for t in claude_topics if paper.in_categories(t.categories)]
        if eligible:
            candidates.append((paper, eligible))
    return candidates


def looking_for_text(topic, config):
    """The review brief for a Claude-mode topic; falls back to the config's filter criteria."""
    if topic.looking_for:
        return topic.looking_for
    filt = config.get('filter') or {}
    parts = [f'Papers relevant to the topic "{topic.name}".']
    if filt.get('relevance_criteria'):
        parts.append(filt['relevance_criteria'])
    if filt.get('relevant_topics'):
        parts.append("Relevant topics: " + ", ".join(filt['relevant_topics']) + ".")
    return " ".join(parts)


def load_unprocessed_candidates(config, today):
    """{paper id: [topic names]} from today's candidates file when the Claude review has not run.

    A second run on the same day must not lose them: the harvest store already knows
    the papers, so they would not come back as new, and they are already marked seen.
    """
    path = config_data_dir(config) / CANDIDATES_DIR / f"{today}.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError as e:
        logging.getLogger(__name__).warning("Candidates file %s unreadable (%s); ignored", path, e)
        return {}
    if data.get("processed_at"):
        return {}
    return {item.get("id"): list(item.get("topics", [])) for item in data.get("papers", []) if item.get("id")}


def write_candidates(config, today, store, claude_topics, candidates, digest_path):
    """Record the Claude review's input for /generate-research-digest.

    `candidates` is a list of (Paper, [eligible topic names]). Every Claude-mode topic's
    brief is included once; paper bodies stay in the harvest files. Returns the path, or
    None when there is nothing to review.
    """
    if not candidates:
        return None
    candidates_dir = config_data_dir(config) / CANDIDATES_DIR
    candidates_dir.mkdir(parents=True, exist_ok=True)
    filt = config.get('filter') or {}
    payload = {
        'date': today,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'data_dir': str(store.data_dir),
        'digest_path': str(digest_path),
        'exclude': list(filt.get('irrelevant_topics') or []),
        'topics': [
            {'name': t.name, 'looking_for': looking_for_text(t, config), 'keywords': list(t.keywords)}
            for t in claude_topics
        ],
        'papers': [{'id': paper.id, 'topics': names} for paper, names in candidates],
    }
    path = candidates_dir / f"{today}.json"
    path.write_text(json.dumps(payload, indent=2))
    return path


def prune_candidates(config, today_utc, keep_days=CANDIDATES_KEEP_DAYS):
    candidates_dir = config_data_dir(config) / CANDIDATES_DIR
    if not candidates_dir.exists():
        return
    cutoff = today_utc - timedelta(days=keep_days)
    for path in candidates_dir.glob("*.json"):
        try:
            if datetime.strptime(path.stem, "%Y-%m-%d").date() < cutoff:
                path.unlink()
        except ValueError:
            continue


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Harvest arXiv, search Google Scholar on Sundays, write today's digest.")
    parser.add_argument("--force", action="store_true",
                        help="rebuild today's digest even though one with papers already exists")
    return parser.parse_args(argv)


def main(argv=None):
    opts = parse_args(argv)
    config = load_config()
    logger = setup_logging()
    logger.info("Starting fetch_papers.py")

    if config.get('arxiv'):
        logger.warning("config.yaml: the 'arxiv' section (max_results, days_back) is no longer used; "
                       "arXiv is harvested in full and matched per topic")

    research_root = Path(config['paths']['research_root']).expanduser().resolve()
    topics = load_topics(config_data_dir(config) / "keywords.md")
    for topic in topics:
        for warning in topic.warnings:
            logger.warning('topic "%s": %s', topic.name, warning)
    print(f"Found {len(topics)} topics", flush=True)

    today = local_now().strftime('%Y-%m-%d')
    today_utc = utc_today()
    is_weekly = today_is_sunday()
    notes = []

    digest_path = research_root / config['paths']['daily_digests'] / f"{today}.md"
    if has_content(digest_path) and not opts.force:
        print(f"\nToday's digest already has papers: {digest_path}", flush=True)
        print("  A second run would rebuild it from scratch, and papers already recorded as seen would not "
              "come back. Nothing was changed. Run /generate-research-digest to complete a pending Claude "
              "review, or rerun with --force to rebuild the digest anyway.", flush=True)
        return 1
    carried = load_unprocessed_candidates(config, today)

    # --- arXiv harvest ---------------------------------------------------------
    store = HarvestStore(config_data_dir(config))
    from_date, cap_note = store.window_start(today_utc)
    if cap_note:
        notes.append(f"arXiv catch-up was capped: {cap_note}.")
    new_papers = []
    harvest_failed = None
    print(f"\nHarvesting arXiv via OAI-PMH from {from_date.isoformat()}...", flush=True)
    try:
        records = harvest(from_date)
    except HarvestError as e:
        harvest_failed = str(e)
        print(f"  ✗ arXiv harvest failed: {e}", flush=True)
        notes.append(f"arXiv harvest failed ({e}). The next run will catch up from {from_date.isoformat()}.")
    else:
        new_papers = [p for p in records if p.is_new(today_utc)]
        new_papers = store.add(new_papers)
        if records:
            latest = max(p.datestamp for p in records)
            store.set_last_datestamp(date.fromisoformat(latest))
        removed = store.prune(today_utc)
        print(f"  {len(records)} records since {from_date.isoformat()}; {len(new_papers)} new papers not seen before"
              + (f"; pruned {len(removed)} old harvest file(s)" if removed else ""), flush=True)
    prune_candidates(config, today_utc)

    # --- keyword pass: a keyword topic claims what its keywords match, first topic wins ---
    previously_seen = load_seen_arxiv_papers(config)
    claimed = set()
    sections = []
    claude_topics = []
    scholar_skipped = 0
    keyword_problems = []

    for topic_num, topic in enumerate(topics, 1):
        print(f"\n[{topic_num}/{len(topics)}] '{topic.name}' (mode: {topic.mode}, "
              f"categories: {', '.join(topic.categories) or 'all'}, {len(topic.keywords)} keywords)", flush=True)
        queries, problems = compile_keywords(topic)
        for problem in problems:
            logger.warning("keyword skipped: %s", problem)
        keyword_problems.extend(problems)

        pool, matched = keyword_matches(topic, new_papers, queries, previously_seen | claimed)
        claimed.update(p.url for p in matched)
        entries = [paper_entry(p) for p in matched]
        if topic.uses_claude:
            claude_topics.append(topic)
        if harvest_failed is None:
            print(f"  arXiv: {len(pool)} new papers in the topic's categories, {len(matched)} keyword matches", flush=True)

        topic_notes = []
        if is_weekly and not topic.keywords:
            scholar_skipped += 1
            topic_notes.append("Google Scholar skipped for this topic: no keywords")
            print("  Google Scholar skipped: no keywords", flush=True)

        sections.append(TopicSection(topic.name, entries, 0, topic_notes))

    # --- Google Scholar: one pass over every unique keyword, within the Sunday budget ---
    scholar = None
    if is_weekly:
        settings = scholar_settings(config)
        for warning in settings.warnings:
            logger.warning("config.yaml: %s", warning)
        scholar = run_scholar(config, topics, settings)
        waiting = Counter(name for _, name in scholar.waiting)
        for section in sections:
            section.entries.extend(scholar.entries.get(section.name, []))
            if waiting[section.name]:
                section.notes.append(f"{waiting[section.name]} of this topic's Google Scholar keywords wait for "
                                     f"next Sunday (weekly budget of {settings.budget}).")

    # --- Claude pool: every unclaimed new paper in any Claude topic's categories, once ---
    candidates = claude_pool(new_papers, claude_topics, previously_seen | claimed)
    if carried:
        by_id = {paper.id: (paper, names) for paper, names in candidates}
        known = {p.id: p for papers in store.load().values() for p in papers}
        claude_names = [t.name for t in claude_topics]
        for pid, names in carried.items():
            names = [n for n in names if n in claude_names]
            if not names or pid not in known:
                continue
            if pid in by_id:
                merged = by_id[pid][1] + [n for n in names if n not in by_id[pid][1]]
                by_id[pid] = (by_id[pid][0], merged)
            else:
                by_id[pid] = (known[pid], names)
        candidates = list(by_id.values())
    for section in sections:
        section.pending = sum(1 for _, names in candidates if section.name in names)
    if claude_topics and harvest_failed is None:
        print(f"\nClaude review: {len(candidates)} papers to read once, eligible for "
              + ", ".join(f"'{s.name}' ({s.pending})" for s in sections if s.pending), flush=True)
    newly_seen = claimed | {paper.url for paper, _ in candidates}

    # --- digest ----------------------------------------------------------------
    if keyword_problems:
        notes.append("Some keywords use syntax the matcher does not support and were skipped: "
                     + "; ".join(keyword_problems) + ".")
    if scholar and scholar.stop:
        notes.append(f"SerpAPI refused Google Scholar searches after {scholar.stopped_after} of {scholar.chosen} "
                     f"queries ({scholar.stop}); the rest go first next Sunday.")
    if scholar and scholar.failures:
        notes.append(f"Google Scholar failed for {scholar.failures} quer{'y' if scholar.failures == 1 else 'ies'}; "
                     "see fetch_papers.log.")
    if harvest_failed and scholar and scholar.ran and not scholar.stop and not scholar.failures:
        notes.append("Google Scholar results are unaffected.")
    note = " ".join(notes) if notes else None

    if harvest_failed:
        empty_message = "arXiv could not be harvested; see the note above."
    else:
        empty_message = f"The harvest found {len(new_papers)} new arXiv papers; none matched a topic."

    # The digest is written before the tracking files: if it fails, nothing is marked seen
    # and the papers come back next run instead of vanishing.
    total_papers = write_digest(sections, digest_path, note=note, empty_message=empty_message, today=today)
    save_seen_arxiv_papers(config, previously_seen | newly_seen)
    if scholar:
        save_scholar_run(config, scholar)
    candidates_path = write_candidates(config, today, store, claude_topics, candidates, digest_path)

    marker = "⚠" if note else "✓"
    print(f"\n{marker} Generated digest with {total_papers} papers: {digest_path}", flush=True)
    if candidates_path:
        print(f"  {len(candidates)} papers await the Claude review in {candidates_path}; run /generate-research-digest", flush=True)
    if scholar and scholar.ran:
        print(f"  Google Scholar: searched {scholar.searched} of {len(scholar.queries)} queries (budget {scholar.budget}), "
              f"{scholar.papers} papers"
              + (f"; {scholar.searched_today} already searched today" if scholar.searched_today else "")
              + (f"; {len(scholar.waiting)} wait for next Sunday" if scholar.waiting else ""), flush=True)
    if scholar_skipped:
        print(f"  Google Scholar skipped for {scholar_skipped} topic(s) without keywords", flush=True)
    if note:
        print(f"  {note}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
