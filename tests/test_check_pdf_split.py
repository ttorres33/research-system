"""Tests for scripts/utilities/check_pdf_split.py: the one-agent-or-split decision."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from pypdf import PdfWriter

from tests.support import fixture  # noqa: F401  (puts scripts/utilities on sys.path)

import check_pdf_split as cps


def write_pdf(path, total_pages):
    writer = PdfWriter()
    for _ in range(total_pages):
        writer.add_blank_page(width=200, height=200)
    with open(path, "wb") as f:
        writer.write(f)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, path):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cps.main([str(path)])
        return code, json.loads(out.getvalue())

    def test_short_small_pdf_goes_to_one_agent(self):
        pdf = self.dir / "short.pdf"
        write_pdf(pdf, cps.MAX_PAGES_FOR_ONE_AGENT)

        code, result = self.run_main(pdf)

        self.assertEqual(code, 0)
        self.assertFalse(result["split"])
        self.assertEqual(result["pages"], cps.MAX_PAGES_FOR_ONE_AGENT)
        self.assertEqual(result["bytes"], pdf.stat().st_size)
        self.assertTrue(result["reason"].endswith(": one agent"), result["reason"])

    def test_more_pages_than_one_agent_gets_splits(self):
        pdf = self.dir / "long.pdf"
        write_pdf(pdf, cps.MAX_PAGES_FOR_ONE_AGENT + 1)

        code, result = self.run_main(pdf)

        self.assertEqual(code, 0)
        self.assertTrue(result["split"])
        self.assertIn(f"more than {cps.MAX_PAGES_FOR_ONE_AGENT} pages", result["reason"])
        self.assertNotIn("20 MB", result["reason"])

    def test_file_at_the_read_tool_limit_splits(self):
        pdf = self.dir / "big.pdf"
        write_pdf(pdf, 3)

        with mock.patch.object(cps.os.path, "getsize", return_value=cps.READ_TOOL_MAX_BYTES):
            code, result = self.run_main(pdf)

        self.assertEqual(code, 0)
        self.assertTrue(result["split"])
        self.assertEqual(result["reason"], "3 pages, 20.0 MB: over the Read tool's 20 MB limit")

    def test_both_rules_are_named(self):
        pdf = self.dir / "huge.pdf"
        write_pdf(pdf, cps.MAX_PAGES_FOR_ONE_AGENT + 1)

        with mock.patch.object(cps.os.path, "getsize", return_value=cps.READ_TOOL_MAX_BYTES * 2):
            _, result = self.run_main(pdf)

        self.assertIn("more than 40 pages and over the Read tool's 20 MB limit", result["reason"])

    def test_unreadable_file_is_an_error(self):
        bad = self.dir / "bad.pdf"
        bad.write_text("not a pdf")

        code, result = self.run_main(bad)

        self.assertEqual(code, 1)
        self.assertIn("error", result)
        self.assertNotIn("split", result)

    def test_missing_file_is_an_error(self):
        code, result = self.run_main(self.dir / "nope.pdf")
        self.assertEqual(code, 1)
        self.assertIn("error", result)

    def test_usage(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cps.main([])
        self.assertEqual(code, 1)
        self.assertIn("Usage", json.loads(out.getvalue())["error"])


if __name__ == "__main__":
    unittest.main()
