#!/usr/bin/env python3
"""Decide whether a PDF goes to one summarizer agent or is split into chunks first.

  check_pdf_split.py PDF

prints {"pages": N, "bytes": B, "split": true|false, "reason": "..."} and exits 0, or
{"error": "..."} and exits 1 when the file cannot be opened. /generate-research-digest
and /research-summary call this before summarizing, so the rule lives in one place.

Why these two rules (verified 2026-09-16): the Read tool hands an agent the whole PDF in
one call, about 2,300 tokens a page, so splitting is the only thing that bounds what one
agent takes in; and the Read tool refuses any file over 20 MB outright.
"""

import json
import logging
import os
import sys

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)  # the JSON error is the report; pypdf's warnings are noise here

MAX_PAGES_FOR_ONE_AGENT = 40      # longer PDFs are split so each agent reads a 4-15 page chunk
READ_TOOL_MAX_BYTES = 20_000_000  # the Read tool refuses larger files ("exceeds maximum allowed size of 20MB")


def check(pdf_path):
    size = os.path.getsize(pdf_path)
    pages = len(PdfReader(pdf_path).pages)

    reasons = []
    if pages > MAX_PAGES_FOR_ONE_AGENT:
        reasons.append(f"more than {MAX_PAGES_FOR_ONE_AGENT} pages")
    if size >= READ_TOOL_MAX_BYTES:
        reasons.append("over the Read tool's 20 MB limit")

    summary = f"{pages} pages, {size / 1_000_000:.1f} MB"
    return {
        "pages": pages,
        "bytes": size,
        "split": bool(reasons),
        "reason": f"{summary}: {' and '.join(reasons) if reasons else 'one agent'}",
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(json.dumps({"error": "Usage: check_pdf_split.py <pdf_path>"}))
        return 1
    try:
        result = check(argv[0])
    except Exception as e:
        print(json.dumps({"error": str(e)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
