---
name: test-keywords
description: Show what each topic and keyword would match against the last week of arXiv papers, before it reaches a digest
allowed-tools: [Read, Bash]
---

# Test Keywords Command

Run the keyword dry run and help the user read it. Nothing is written; the daily run is
not affected.

## Step 1: Load Configuration

1. Read `~/.claude/research-system-config/config.yaml`
2. Extract `paths.research_root` and `paths.data`; the harvest files live in
   `research_root/[paths.data]/arxiv-harvest/`

## Step 2: Run the Dry Run

**Check the plugin's Python environment first:** run `sh ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/env_status.sh`. If it doesn't print `ready`, show the user its message and stop.

1. Check for harvest files:
   ```bash
   ls "[research_root]/[paths.data]/arxiv-harvest/" 2>/dev/null
   ```
2. If there are files, run:
   ```bash
   ~/.claude/research-system-config/venv/bin/python ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/keyword_dryrun.py
   ```
   If there are none (first day, or the scheduled run has not happened yet), add `--harvest`
   so one day is fetched into memory; this takes a few seconds and is not saved.
3. Capture the output.

## Step 3: Explain the Output

The output starts with two Google Scholar lines: how many unique keywords the topics have
(a keyword listed by two topics is searched once), and how that compares with the Sunday
budget (`searches_per_sunday`, default 50). Each unique keyword costs one SerpAPI search a
Sunday. Past the budget, the extra keywords take turns sitting out a Sunday, so they are
still searched, just less often. These lines need only keywords.md, so they appear even
when there are no harvest files.

For each topic the script then prints the number of new papers per day in its categories,
then one line per keyword with hits per day and up to five sample titles, and for a
Claude-mode topic the number of papers the review would read each day.

Walk the user through what stands out:
- **Keywords flagged `high volume`** almost always match a different meaning of the phrase
  ("active learning" is a machine-learning technique; "decision making" appears in control
  and robotics papers). Suggest a category restriction for the topic or a narrower phrase.
- **Keywords flagged `no hits`** may be fine (specific phrases hit rarely) or may need a
  plural, a synonym, or a hyphen removed. Remind the user that matching is whole-word and
  case-insensitive with no stemming: `worker` does not match "workers". Offer the OR
  form, `(worker OR workers)`, never stemming or a wildcard: the old arXiv search API
  stemmed every word across all fields, and that was the source of most off-topic papers
  in digests, so whole-word matching is strict on purpose.
- **Keywords flagged `UNSUPPORTED`** use arXiv API syntax the matcher does not support
  (`cat:`, `ti:`, `*`). The arXiv matching skips them until they are fixed, but Google
  Scholar still searches them as written, so they still cost a Scholar search.
- **Unique keywords over the Scholar budget**: say how many sit out each Sunday. If that
  bothers the user, the options are fewer or merged keywords, or a higher
  `searches_per_sunday` (above 50, a five-Sunday month can run out of SerpAPI's free 250).
- **Claude review size** is shown per topic and, on the last line, in total: Claude reads
  each paper once however many Claude topics could take it. A topic over 60 a day is one
  the wizard would put in keyword mode; a total up to about 100 a day is a quick morning step.
- Sample titles show whether a keyword is finding what the user meant. Point at concrete
  titles rather than describing them.

## Step 4: Offer Changes

Offer to edit `research_root/.research-data/keywords.md` with the specific changes
discussed (a `categories:` line, a `mode:` line, a rephrased keyword). See
`config/README.md` in the plugin for the settings and syntax. Do not edit the file
without the user agreeing to each change.

## Error Handling

- **Config not found**: Run `/setup-research-automation` first
- **No harvest files and `--harvest` fails**: arXiv's OAI-PMH endpoint is unreachable; try again later
- **Python errors**: Show the full output
