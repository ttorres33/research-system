#!/usr/bin/env python3
"""Merge the section summaries of a large PDF into one Notes file.

/generate-research-digest and /research-summary split a PDF that check_pdf_split.py says
to split (more than 40 pages, or 20 MB and over) into chunk PDFs (split_pdf_by_sections.py),
have one research-summarizer agent write a summary per chunk, then call

  merge_section_summaries.py SECTIONS_DIR SUMMARIES_DIR OUTPUT

which checks that every chunk PDF in SECTIONS_DIR has a same-named, non-empty .md in SUMMARIES_DIR,
takes the title and date from the first section that has them, unions the tags, and
appends the section bodies in chunk order with their frontmatter removed. Each chunk's
agent writes its own "## Key Findings" block; the merge moves them all into one block
after the first section of the merged file.

Python does the merge so the agent only passes paths. If any section's summary is
missing, unreadable or empty, nothing is written (exit 2) so that agent can be re-run and the
merge repeated.
A section file without a frontmatter block is kept whole: nothing is ever cut on a guess.
"""

import argparse
import json
import sys
from pathlib import Path

MAX_TAGS = 10  # the merged header keeps the tags that the most sections share
KEY_FINDINGS = "## key findings"  # the heading the summarizer agent inserts, compared lower-case


def split_frontmatter(text):
    """Return (fields, body, problem) for one section file.

    fields holds whatever of tags, title and date the frontmatter carried. problem is
    None when a block was found and removed; otherwise it says why the whole text is
    returned as the body.
    """
    lines = text.splitlines()

    first = 0
    while first < len(lines) and not lines[first].strip():
        first += 1
    if first >= len(lines) or lines[first].rstrip() != "---":
        return {}, text, "no frontmatter"

    for closing in range(first + 1, len(lines)):
        if lines[closing].rstrip() == "---":
            return parse_fields(lines[first + 1:closing]), "\n".join(lines[closing + 1:]), None
        if lines[closing].startswith("#"):
            break  # a heading: the block never closed, and a later --- rule must not be taken for its fence

    return {}, text, "frontmatter never closes"


def parse_fields(lines):
    """Read tags, title and date line by line; the agent hand-writes this block, so no YAML parser."""
    fields = {}
    collecting_tags = False
    for line in lines:
        if collecting_tags and line.strip().startswith("- "):
            fields["tags"].append(_unquote(line.strip()[2:].strip()))
            continue
        collecting_tags = False

        key, sep, value = line.partition(":")
        if not sep or line[:1].isspace():
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "tags":
            if value:
                fields["tags"] = [_unquote(t.strip()) for t in value.strip("[]").split(",") if t.strip()]
            else:
                fields["tags"] = []  # block list follows
                collecting_tags = True
        elif key in ("title", "date"):
            fields[key] = _unquote(value)
    return fields


def _unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def extract_key_findings(body):
    """Return (body without its Key Findings blocks, the content lines of those blocks).

    A block runs from a "## " heading that starts with "Key Findings" (any case, any
    trailing text, so "## Key Findings and Limitations" counts too) to the line before
    the next "## " heading or the end of the body; "### " subheadings inside it travel
    with it. The "---" rule the summarizer puts before the heading goes with the block.
    """
    kept, findings = [], []
    in_block = False
    for line in body.split("\n"):
        if line.startswith("## "):
            in_block = line.strip().lower().startswith(KEY_FINDINGS)
            if in_block:
                trailing = 0
                while trailing < len(kept) and not kept[-1 - trailing].strip():
                    trailing += 1
                if len(kept) > trailing and kept[-1 - trailing].strip() == "---":
                    del kept[-1 - trailing:]
                continue
        (findings if in_block else kept).append(line)
    return "\n".join(kept), findings


def insert_after_first_section(body, block_lines):
    """Place block_lines before the merged body's second "## " heading, or at its end."""
    lines = body.split("\n")
    headings = [i for i, line in enumerate(lines) if line.startswith("## ")]
    block = "\n".join(block_lines)
    if len(headings) < 2:
        return body.rstrip("\n") + "\n\n" + block
    at = headings[1]
    return "\n".join(lines[:at]).rstrip("\n") + "\n\n" + block + "\n\n" + "\n".join(lines[at:])


def merge(sections_dir, summaries_dir, output_path):
    sections_dir, summaries_dir, output_path = Path(sections_dir), Path(summaries_dir), Path(output_path)

    for directory in (sections_dir, summaries_dir):
        if not directory.is_dir():
            print(f"{directory} is not a directory", file=sys.stderr)
            return 1

    stems = sorted(p.stem for p in sections_dir.glob("*.pdf"))
    if not stems:
        print(f"no chunk PDFs in {sections_dir}; nothing to merge", file=sys.stderr)
        return 1
    summaries = {p.stem: p for p in summaries_dir.glob("*.md")}
    if not summaries:
        print(f"no section summaries in {summaries_dir}; nothing to merge", file=sys.stderr)
        return 1

    # Read every summary before deciding: a missing, unreadable or empty one means nothing is written
    texts = {}
    problems = []
    for stem in stems:
        path = summaries.get(stem)
        if path is None:
            problems.append(f"missing summary for {stem}.pdf")
            continue
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"cannot read {path.name}: {e}")
            continue
        if not text.strip():
            problems.append(f"{path.name} is empty")
            continue
        texts[stem] = text
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print("nothing written. Re-run the agent for each section above and merge again.", file=sys.stderr)
        return 2
    for stem in sorted(set(summaries) - set(stems)):
        print(f"warning: {stem}.md matches no chunk PDF; ignored", file=sys.stderr)

    title = date = None
    tag_order = {}  # lower-case tag -> [first spelling, sections it appears in, first-seen index]
    bodies = []
    findings = []  # content lines of every chunk's Key Findings block, in chunk order
    sections_with_findings = 0
    for stem in stems:
        path = summaries[stem]
        fields, body, problem = split_frontmatter(texts[stem])
        if problem:
            print(f"warning: {path.name}: {problem}; kept the whole file as body", file=sys.stderr)
        elif not body.strip():
            print(f"warning: {path.name}: frontmatter but no body", file=sys.stderr)
        body, found = extract_key_findings(body)
        content = [line for line in found if line.strip()]
        if content:
            sections_with_findings += 1
            findings.extend(content)
        title = title or fields.get("title")
        date = date or fields.get("date")
        for tag in dict.fromkeys(t.lower() for t in fields.get("tags", [])):
            spelling = next(t for t in fields["tags"] if t.lower() == tag)
            entry = tag_order.setdefault(tag, [spelling, 0, len(tag_order)])
            entry[1] += 1
        bodies.append(body.strip("\n"))
        print(f"{path.name}: {len(fields.get('tags', []))} tags, title {'found' if fields.get('title') else 'not found'}")

    if not title:
        print("warning: no section summary had a title", file=sys.stderr)
    tags = [entry[0] for entry in sorted(tag_order.values(), key=lambda e: (-e[1], e[2]))][:MAX_TAGS]

    header = ["---", f"tags: [{', '.join(tags)}]"]
    if title:
        header.append(f"title: {json.dumps(title, ensure_ascii=False)}")
    if date:
        header.append(f"date: {json.dumps(date, ensure_ascii=False)}")
    header.append("---")

    merged = "\n\n".join(b for b in bodies if b)
    if findings:
        unique = list(dict.fromkeys(findings))  # verbatim repeats once (a repeated "### " subheading too)
        merged = insert_after_first_section(merged, ["## Key Findings", ""] + unique)
        print(f"Key Findings: consolidated from {sections_with_findings} section(s)")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(header) + "\n\n" + merged + "\n")
    print(f"merged {len(stems)} sections into {output_path}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sections_dir", help="directory of chunk PDFs written by split_pdf_by_sections.py")
    parser.add_argument("summaries_dir", help="directory of the agents' section summaries (same stems, .md)")
    parser.add_argument("output", help="the Notes file to write")
    args = parser.parse_args(argv)
    return merge(args.sections_dir, args.summaries_dir, args.output)


if __name__ == "__main__":
    sys.exit(main())
