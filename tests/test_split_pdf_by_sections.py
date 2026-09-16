"""Tests for scripts/utilities/split_pdf_by_sections.py: coalescing outline sections into
chunks, the page-run fallback, and the outline walk against real and stubbed PDFs."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader, PdfWriter

from tests.support import fixture  # noqa: F401  (puts scripts/utilities on sys.path)

import split_pdf_by_sections as sp


def section(title, start, end):
    return {"title": title, "start_page": start, "end_page": end}


def spans(chunks):
    return [(c["start_page"], c["end_page"]) for c in chunks]


def pages(chunks):
    out = []
    for c in chunks:
        out.extend(range(c["start_page"], c["end_page"] + 1))
    return out


# The outline of the 17-page paper from 2026-09-16 (arXiv:2609.15849): 35 entries at two
# levels, nine distinct start pages, first bookmark on page 1. (title, page, nested)
PAPER_OUTLINE = [
    ("Introduction", 1, False),
    ("Related Work", 1, False),
    ("LLMs as Opinion Proxies", 1, True),
    ("Motivated Reasoning and Belief Revision", 2, True),
    ("Sycophancy in LLMs", 2, True),
    ("Stereotype, Bias, and Intergroup Contact", 2, True),
    ("The Deliberative Polling Diagnostic Framework", 2, False),
    ("Framework Design", 2, True),
    ("Why Deliberative Polling?", 2, True),
    ("Experimental Setup", 3, False),
    ("Human Baseline: America in One Room", 3, True),
    ("Models and Scale", 3, True),
    ("Question Categories", 3, True),
    ("Outgroup Question Format", 3, True),
    ("Measurement and Statistical Methods", 4, True),
    ("RQ1: Impact of LLMs on Belief Revision", 4, False),
    ("Aggregate Results: Every Model Fails Differently", 4, True),
    ("Selectivity: Failures Concentrate on Identity-Relevant Content", 4, True),
    ("Symmetry: All Partisan Groups Reverse", 5, True),
    ("RQ2: Mechanisms Driving Failure", 5, False),
    ("Content Trigger Experiment", 5, True),
    ("Outgroup vs. Ingroup Control", 5, True),
    ("Ruling Out Alternative Explanations", 6, True),
    ("Self-Sycophancy: The Best-Supported Behavioral Account", 6, True),
    ("Exploratory Analysis: Can Interventions Mitigate Self-Sycophancy?", 7, False),
    ("Implications", 7, False),
    ("Validation Protocol", 7, True),
    ("Model Selection", 7, True),
    ("LLM Cognition", 7, True),
    ("Conclusion", 8, False),
    ("Prompt Templates", 11, False),
    ("Detailed Experimental Conditions", 11, False),
    ("Detailed Outgroup Analysis", 11, False),
    ("Threshold Sensitivity Analysis", 11, False),
    ("Per-Partisan Breakdown", 11, False),
]


def write_pdf(path, total_pages, outline=()):
    writer = PdfWriter()
    for _ in range(total_pages):
        writer.add_blank_page(width=200, height=200)
    parent = None
    for title, page, nested in outline:
        item = writer.add_outline_item(title, page, parent=parent if nested else None)
        if not nested:
            parent = item
    with open(path, "wb") as f:
        writer.write(f)


class CoalesceTests(unittest.TestCase):
    def test_one_page_sections_accumulate_to_the_target(self):
        chunks = sp.coalesce([section(f"S{i}", i, i) for i in range(10)])
        self.assertEqual(spans(chunks), [(0, 3), (4, 9)])  # the two-page tail folds into the second chunk
        self.assertEqual(chunks[0]["title"], "S0, S1, S2, S3")
        self.assertEqual(pages(chunks), list(range(10)))

    def test_short_run_closes_before_a_section_it_cannot_absorb(self):
        chunks = sp.coalesce([section("A", 0, 2), section("B", 3, 16)])
        self.assertEqual(spans(chunks), [(0, 2), (3, 16)])  # 3 pages: the target is not a guarantee
        self.assertEqual(pages(chunks), list(range(17)))

    def test_long_section_is_cut_into_max_runs(self):
        chunks = sp.coalesce([section("A", 0, 39)])
        self.assertEqual(spans(chunks), [(0, 14), (15, 29), (30, 39)])
        self.assertEqual([c["title"] for c in chunks], ["A (pages 1-15)", "A (pages 16-30)", "A (pages 31-40)"])

    def test_remainder_of_a_long_section_keeps_accumulating(self):
        chunks = sp.coalesce([section("A", 0, 16), section("B", 17, 18)])
        self.assertEqual(spans(chunks), [(0, 14), (15, 18)])
        self.assertEqual(chunks[1]["title"], "A (pages 16-17), B")

    def test_short_tail_folds_into_previous_chunk(self):
        chunks = sp.coalesce([section("A", 0, 3), section("B", 4, 7), section("C", 8, 8)])
        self.assertEqual(spans(chunks), [(0, 3), (4, 8)])
        self.assertEqual(chunks[-1]["title"], "B, C")

    def test_short_tail_stays_when_folding_would_exceed_the_cap(self):
        chunks = sp.coalesce([section("A", 0, 14), section("B", 15, 15)])
        self.assertEqual(spans(chunks), [(0, 14), (15, 15)])

    def test_no_chunk_exceeds_the_cap(self):
        sections = [section("A", 0, 2), section("B", 3, 15), section("C", 16, 30), section("D", 31, 31)]
        chunks = sp.coalesce(sections)
        self.assertTrue(all(c["end_page"] - c["start_page"] + 1 <= sp.MAX_CHUNK_PAGES for c in chunks))
        self.assertEqual(pages(chunks), list(range(32)))


class Item:
    def __init__(self, title):
        self.title = title


class StubReader:
    """Enough of PdfReader for extract_sections: pages, outline and destination lookup."""

    def __init__(self, total_pages, outline, page_of, outline_error=None):
        self.pages = [None] * total_pages
        self._outline = outline
        self._page_of = page_of
        self._outline_error = outline_error

    @property
    def outline(self):
        if self._outline_error:
            raise self._outline_error
        return self._outline

    def get_destination_page_number(self, item):
        page = self._page_of[item.title]
        if isinstance(page, Exception):
            raise page
        return page  # None is what pypdf returns for a destination it cannot resolve


class OutlineTests(unittest.TestCase):
    def test_first_section_extends_back_to_page_zero(self):
        reader = StubReader(12, [Item("Intro"), Item("Methods")], {"Intro": 3, "Methods": 8})
        sections = sp.extract_from_outline(reader.outline, reader)
        self.assertEqual(spans(sections), [(0, 7), (8, 11)])

    def test_same_page_bookmarks_collapse_to_the_first_and_order_is_by_page(self):
        outline = [Item("Appendix"), Item("Intro"), [Item("Intro detail"), Item("Methods")]]
        reader = StubReader(10, outline, {"Appendix": 8, "Intro": 0, "Intro detail": 0, "Methods": 4})
        sections = sp.extract_from_outline(reader.outline, reader)
        self.assertEqual([s["title"] for s in sections], ["Intro", "Methods", "Appendix"])
        self.assertEqual(spans(sections), [(0, 3), (4, 7), (8, 9)])

    def test_unresolvable_or_out_of_range_entries_are_skipped(self):
        reader = StubReader(10, [Item("Intro"), Item("Broken"), Item("Raises"), Item("Beyond"), Item("Methods")],
                            {"Intro": 0, "Broken": None, "Raises": KeyError("/D"), "Beyond": 40, "Methods": 5})
        sections = sp.extract_from_outline(reader.outline, reader)
        self.assertEqual([s["title"] for s in sections], ["Intro", "Methods"])

    def test_undecodable_title_becomes_text(self):
        reader = StubReader(10, [Item(b"Intro \xff"), Item("Methods")], {b"Intro \xff": 0, "Methods": 5})
        sections = sp.extract_from_outline(reader.outline, reader)
        self.assertEqual(sections[0]["title"], "Intro \ufffd")
        self.assertEqual(", ".join(s["title"] for s in sp.coalesce(sections)), "Intro \ufffd, Methods")

    def test_outline_that_cannot_be_read_falls_back_to_page_runs(self):
        reader = StubReader(20, None, {}, outline_error=KeyError("/First"))
        self.assertEqual(spans(sp.extract_sections(reader)), [(0, 14), (15, 19)])

    def test_empty_outline_falls_back_to_page_runs(self):
        reader = StubReader(20, [], {})
        self.assertEqual(spans(sp.extract_sections(reader)), [(0, 14), (15, 19)])


class SplitFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_nested_outline_paper_splits_into_a_few_chunks_covering_every_page_once(self):
        pdf = self.dir / "paper.pdf"
        write_pdf(pdf, 17, PAPER_OUTLINE)
        out = self.dir / "sections"

        result = sp.split_pdf_by_sections(str(pdf), str(out))

        self.assertNotIn("error", result)
        self.assertEqual(result["total_pages"], 17)
        self.assertEqual(spans(result["sections"]), [(0, 3), (4, 7), (8, 16)])
        self.assertEqual(pages(result["sections"]), list(range(17)))
        self.assertTrue(all(s["page_count"] <= sp.MAX_CHUNK_PAGES for s in result["sections"]))
        names = [Path(s["file_path"]).name for s in result["sections"]]
        self.assertEqual(names, ["000_Introduction.pdf", "001_Measurement and Statistical Methods.pdf", "002_Conclusion.pdf"])
        # The first bookmark on each page names the section (page 2's is a nested one)
        self.assertEqual(result["sections"][0]["title"],
                         "Introduction, Motivated Reasoning and Belief Revision, Experimental Setup")
        self.assertEqual(result["sections"][2]["title"], "Conclusion, Prompt Templates")
        for s in result["sections"]:
            self.assertEqual(len(PdfReader(s["file_path"]).pages), s["page_count"])
        json.dumps(result)  # what the command reads

    def test_outline_title_cannot_escape_the_output_directory(self):
        pdf = self.dir / "hostile.pdf"
        write_pdf(pdf, 20, [("../../evil/..", 0, False), ("A/B: C.D", 10, False)])
        out = self.dir / "sections"

        result = sp.split_pdf_by_sections(str(pdf), str(out))

        written = sorted(p.name for p in out.iterdir())
        self.assertEqual(written, ["000_evil.pdf", "001_AB CD.pdf"])
        self.assertTrue(all(Path(s["file_path"]).parent == out for s in result["sections"]))

    def test_pdf_without_outline_is_cut_into_fifteen_page_runs(self):
        pdf = self.dir / "plain.pdf"
        write_pdf(pdf, 40)
        out = self.dir / "sections"

        result = sp.split_pdf_by_sections(str(pdf), str(out))

        self.assertEqual([s["page_count"] for s in result["sections"]], [15, 15, 10])
        self.assertEqual([s["title"] for s in result["sections"]], ["Pages 1-15", "Pages 16-30", "Pages 31-40"])
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["000_Pages 1-15.pdf", "001_Pages 16-30.pdf", "002_Pages 31-40.pdf"])

    def test_unreadable_pdf_reports_an_error(self):
        bad = self.dir / "bad.pdf"
        bad.write_text("not a pdf")
        result = sp.split_pdf_by_sections(str(bad), str(self.dir / "sections"))
        self.assertIn("error", result)
        self.assertEqual(result["sections"], [])


if __name__ == "__main__":
    unittest.main()
