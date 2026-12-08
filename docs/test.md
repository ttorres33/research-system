# Tests

Plain `unittest` from the standard library, no test packages. The tests run from the repo's
own environment, `.venv`, built with uv from `requirements.txt`, so they see exactly the
package versions the plugin ships with.

## Setup

From the repo folder, and again after any change to `requirements.txt`:

```bash
uv venv --clear .venv --python 3.13 --managed-python
uv pip install --python .venv/bin/python --require-hashes --only-binary :all: -r requirements.txt
```

`--clear` replaces an old `.venv`, so a package the lockfile drops doesn't stay behind.
`--require-hashes` checks every download against the lockfile's checksums, and
`--only-binary :all:` refuses anything that would have to be built from source.

## Running

From the plugin root:

```bash
.venv/bin/python -m unittest discover -s tests -t . -p "test_*.py"
```

One file:

```bash
.venv/bin/python -m unittest tests.test_arxiv_harvest
```

One case:

```bash
.venv/bin/python -m unittest tests.test_arxiv_harvest.HarvestTests.test_expired_token_restarts_once
```

From another folder, for example to test a git worktree with the main checkout's `.venv`:

```bash
<main checkout>/.venv/bin/python -P -m unittest discover -s <worktree>/tests -t <worktree> -p "test_*.py"
```

`-P` keeps the current folder off the import path, so `tests` is the worktree's, not one in
the folder you run from.

unittest has no option that lists tests without running them. `discover -s tests` searches
only `tests/` and the packages under it, so it never reaches checkouts under
`.claude/worktrees/`.

The suite makes no network calls and writes only to temporary directories.

## Layout

| File | Covers |
|---|---|
| `support.py` | Puts `scripts/automation` and `scripts/utilities` on `sys.path`; loads fixtures |
| `fixtures/` | Two pages of an arXiv OAI-PMH `ListRecords` response and three OAI error bodies |
| `test_arxiv_harvest.py` | Response parsing, the new-paper rule, paging and retries with a scripted session, the harvest state store |
| `test_keyword_match.py` | Keyword syntax, whole-word semantics, precedence, unsupported syntax, `explain()` |
| `test_config.py` | `scholar_settings`: defaults, the 20-result cap, bad values, a missing `google_scholar` block |
| `test_topics.py` | `keywords.md` parsing: settings lines, continuation, defaults, warnings, old-style files; the JSON command-line mode `/configure-topics` uses; `scholar_queries` (order, repeats, whitespace) |
| `test_digest.py` | Paper rendering for arXiv and Scholar entries, section layout, replacing a topic's pending line |
| `test_fetch_papers.py` | `main()` against a scratch research root with the harvest, Scholar and both clocks replaced (the local clock ticks a second per call, as real searches are seconds apart): routing by mode and category, catch-up, harvest failure, Sundays, unsupported syntax, same-day reruns; the Scholar budget and rotation over several Sundays, repeated keywords, SerpAPI refusals (429/401, built as real `serpapi.HTTPError`s) and other errors, skipping without a key or keywords, saving after the digest; the settings `search_scholar_query` sends to SerpAPI, with a fake client |
| `test_apply_claude_triage.py` | Batch preparation, applying kept lists to the digest, malformed and missing agent results, the processed guard |
| `test_split_pdf_by_sections.py` | Coalescing outline sections into 4-15 page chunks, the page-run fallback, the outline walk (same-page bookmarks, page-0 gap, unresolvable entries, unreadable outline) on stubbed and real PDFs |
| `test_merge_section_summaries.py` | Merging section summaries: header from tags, title and date across sections, bodies kept whole without frontmatter, one Key Findings block for the whole paper, missing-summary refusal, exit codes |
| `test_check_pdf_split.py` | The one-agent-or-split decision: page count, the Read tool's 20 MB limit, both at once, unreadable file, usage |
| `test_env_status.py` | `scripts/utilities/env_status.sh`, run with `sh` in a scratch plugin folder with `HOME` set to a scratch folder: no environment, a `python` that isn't executable, no lockfile copy, a copy that differs, a matching copy, the plugin reached through a symlink, and the message naming `/fix-scheduled-scripts` |
| `test_keyword_dryrun.py` | The dry run's Google Scholar cost lines (within and over the budget) and config warnings, per-topic report and flags, `--volumes`, the no-harvest exit code, a missing keywords file |

## Not covered by unit tests

The slash commands (`commands/*.md`) are prompts, so their control flow, for example the
order check in `/filter-research-digest` and the agent spawning in
`/generate-research-digest`, is exercised by running the command in Claude Code, not here.
The scripts they call are tested.

That includes the crontab handling in `/fix-scheduled-scripts` and
`/setup-research-automation`: the `sed` and `grep` expressions that rewrite and check cron
lines live in the command text. When they change, copy them exactly and run them on a sample
crontab file (never your real crontab) with at least these lines:
- an entry already on the plugin's environment
- one on another interpreter
- one with an old plugin path
- one with a quoted path
- one that starts the script through `/usr/bin/env`
- another job with `$` and `%` in it
- another project's `fetch_papers.py`

The research-system lines should move or be reported for a hand edit, and the others must not
change.

## Conventions

- Test files are `tests/test_*.py`; anything else under `tests/` is support code.
- Utility scripts are never named `test_*.py`, so discovery cannot pick them up.
- Network access is stubbed with a scripted session object; see `FakeSession` in
  `test_arxiv_harvest.py`.
