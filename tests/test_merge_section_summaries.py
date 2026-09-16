"""Tests for scripts/utilities/merge_section_summaries.py against temporary section files."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.support import fixture  # noqa: F401  (puts scripts/utilities on sys.path)

import merge_section_summaries as msm


class MergeCase(unittest.TestCase):
    """Temporary sections and summaries directories plus a runner; the test classes below share it."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sections = root / "sections"
        self.summaries = root / "summaries"
        self.output = root / "Notes" / "paper.md"
        self.sections.mkdir()
        self.summaries.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, stem, summary=None):
        """A chunk PDF placeholder and, unless summary is None, its section summary."""
        (self.sections / f"{stem}.pdf").write_bytes(b"")
        if summary is not None:
            (self.summaries / f"{stem}.md").write_text(summary)

    def run_merge(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = msm.main([str(self.sections), str(self.summaries), str(self.output)])
        return code, out.getvalue(), err.getvalue()


class MergeTests(MergeCase):
    def test_merges_header_and_bodies_in_chunk_order(self):
        self.add("000_Introduction", '---\ntags: [LLM, polling, "belief revision"]\ntitle: "Before You Poll"\n'
                                     'date: "September 2026"\n---\n\n## Introduction\n\n- first\n')
        self.add("001_Methods", "---\ntags:\n  - polling\n  - llm\n  - methods\ntitle: \"Before You Poll\"\n---\n"
                                "## Methods\n\n- second\n\n---\n\n## Key Findings\n\n- 42%\n")
        self.add("002_Results", "---\ntags: [results, Polling]\n---\n\n## Results\n\n- third\n\n---\n\n- after a rule\n")

        code, out, err = self.run_merge()

        self.assertEqual(code, 0, err)
        text = self.output.read_text()
        self.assertEqual(text.split("\n")[:5], [
            "---",
            "tags: [polling, LLM, belief revision, methods, results]",  # by section count, then first seen
            'title: "Before You Poll"',
            'date: "September 2026"',
            "---",
        ])
        body = text.split("---\n", 2)[2]
        # Chunk 001's Key Findings moves up after the first section and takes the --- before it; the rule inside Results survives
        self.assertEqual(body, "\n## Introduction\n\n- first\n\n## Key Findings\n\n- 42%\n\n## Methods\n\n- second\n\n## Results\n\n- third\n\n---\n\n- after a rule\n")
        self.assertNotIn("tags:", body)
        self.assertIn("merged 3 sections into", out)
        self.assertEqual(err, "")

    def test_section_without_frontmatter_is_kept_whole(self):
        self.add("000_A", "---\ntags: [a]\ntitle: \"T\"\n---\n\n## A\n\n- one\n")
        self.add("001_B", "## B\n\n- two\n\n## B continued\n\n- three\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 0)
        text = self.output.read_text()
        self.assertIn("## B\n\n- two\n\n## B continued\n\n- three\n", text)
        self.assertIn("warning: 001_B.md: no frontmatter; kept the whole file as body", err)

    def test_unclosed_frontmatter_is_kept_whole(self):
        self.add("000_A", "---\ntags: [a]\n\n## A\n\n- one\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 0)
        text = self.output.read_text()
        self.assertIn("\n---\ntags: [a]\n\n## A\n\n- one\n", text)
        self.assertIn("frontmatter never closes", err)

    def test_title_comes_from_first_section_that_has_one_and_date_is_omitted_when_absent(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## A\n")
        self.add("001_B", "---\ntags: [b]\ntitle: \"From B\"\n---\n\n## B\n")

        code, _, _ = self.run_merge()

        self.assertEqual(code, 0)
        header = self.output.read_text().split("---\n")[1]
        self.assertEqual(header, 'tags: [a, b]\ntitle: "From B"\n')

    def test_title_with_colon_and_quote_survives(self):
        self.add("000_A", '---\ntags: [a]\ntitle: "Attention: Is "All" You Need"\n---\n\n## A\n')

        code, _, _ = self.run_merge()

        self.assertEqual(code, 0)
        self.assertIn('title: "Attention: Is \\"All\\" You Need"\n', self.output.read_text())

    def test_tags_capped_by_section_count(self):
        self.add("000_A", "---\ntags: [t1, t2, t3, t4, t5, t6, t7, t8, t9, t10, t11, t12]\ntitle: \"T\"\n---\n\n## A\n")
        self.add("001_B", "---\ntags: [t12, t11]\n---\n\n## B\n")

        code, _, _ = self.run_merge()

        self.assertEqual(code, 0)
        tags_line = self.output.read_text().split("\n")[1]
        self.assertEqual(tags_line, "tags: [t11, t12, t1, t2, t3, t4, t5, t6, t7, t8]")

    def test_unclosed_frontmatter_before_a_rule_keeps_the_first_section(self):
        self.add("000_A", "---\ntags: [a]\n## Intro\n\n- one\n\n---\n\n## Key Findings\n\n- 42%\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 0)
        text = self.output.read_text()
        self.assertIn("\ntags: [a]\n## Intro\n\n- one\n", text)  # the unclosed block and the Intro stay
        self.assertIn("## Key Findings\n\n- 42%\n", text)
        self.assertIn("frontmatter never closes", err)

    def test_header_only_summary_is_reported(self):
        self.add("000_A", "---\ntags: [a]\ntitle: \"T\"\n---\n\n## A\n\n- one\n")
        self.add("001_B", "---\ntags: [b]\n---\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 0)
        self.assertIn("warning: 001_B.md: frontmatter but no body", err)
        self.assertEqual(self.output.read_text().split("---\n")[2], "\n## A\n\n- one\n")

    def test_empty_summary_counts_as_missing(self):
        self.add("000_A", "---\ntags: [a]\ntitle: \"T\"\n---\n\n## A\n")
        self.add("001_B", "\n\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 2)
        self.assertFalse(self.output.exists())
        self.assertIn("001_B.md is empty", err)

    def test_missing_section_summary_writes_nothing(self):
        self.add("000_A", "---\ntags: [a]\ntitle: \"T\"\n---\n\n## A\n")
        self.add("001_B")
        self.add("002_C", "---\ntags: [c]\n---\n\n## C\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 2)
        self.assertFalse(self.output.exists())
        self.assertIn("missing summary for 001_B.pdf", err)
        self.assertIn("nothing written", err)

    def test_no_summaries_at_all(self):
        self.add("000_A")

        code, _, err = self.run_merge()

        self.assertEqual(code, 1)
        self.assertFalse(self.output.exists())
        self.assertIn("no section summaries", err)

    def test_no_chunk_pdfs(self):
        (self.summaries / "000_A.md").write_text("## A\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 1)
        self.assertFalse(self.output.exists())
        self.assertIn("no chunk PDFs", err)

    def test_directory_that_does_not_exist(self):
        self.add("000_A", "## A\n")
        self.summaries.rename(self.summaries.with_name("gone"))

        code, _, err = self.run_merge()

        self.assertEqual(code, 1)
        self.assertFalse(self.output.exists())
        self.assertIn(f"{self.summaries} is not a directory", err)

    def test_extra_summary_is_ignored_with_a_warning_and_no_title_is_reported(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## A\n")
        (self.summaries / "999_Stray.md").write_text("---\ntags: [stray]\ntitle: \"Stray\"\n---\n\n## Stray\n")

        code, _, err = self.run_merge()

        self.assertEqual(code, 0)
        text = self.output.read_text()
        self.assertEqual(text, "---\ntags: [a]\n---\n\n## A\n")
        self.assertIn("warning: 999_Stray.md matches no chunk PDF; ignored", err)
        self.assertIn("warning: no section summary had a title", err)


class KeyFindingsTests(MergeCase):
    def test_blocks_from_every_chunk_become_one_after_the_first_section(self):
        self.add("000_A", "---\ntags: [a]\ntitle: \"T\"\n---\n\n## Intro\n\n- one\n\n## Key Findings\n\n- 80% reversal\n- d = 0.27\n\n## Related\n\n- two\n")
        self.add("001_B", "---\ntags: [b]\n---\n\n## Methods\n\n- three\n")
        self.add("002_C", "---\ntags: [c]\n---\n\n## Results\n\n- four\n\n## Key Findings\n\n- d = 0.27\n- p < 0.001\n")

        code, out, _ = self.run_merge()

        self.assertEqual(code, 0)
        body = self.output.read_text().split("---\n", 2)[2]
        self.assertEqual(body, "\n## Intro\n\n- one\n\n## Key Findings\n\n- 80% reversal\n- d = 0.27\n- p < 0.001\n\n"
                               "## Related\n\n- two\n\n## Methods\n\n- three\n\n## Results\n\n- four\n")
        self.assertEqual(body.count("## Key Findings"), 1)
        self.assertIn("Key Findings: consolidated from 2 section(s)", out)

    def test_block_at_the_end_of_a_chunk_does_not_swallow_the_next_chunk(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## Intro\n\n- one\n\n## key findings (chunk 1)\n\n- x\n")
        self.add("001_B", "---\ntags: [b]\n---\n\n## Methods\n\n- two\n")

        code, _, _ = self.run_merge()

        self.assertEqual(code, 0)
        body = self.output.read_text().split("---\n", 2)[2]
        self.assertEqual(body, "\n## Intro\n\n- one\n\n## Key Findings\n\n- x\n\n## Methods\n\n- two\n")

    def test_no_key_findings_leaves_bodies_alone(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## Intro\n\n- one\n\n## Related\n\n- two\n")
        self.add("001_B", "---\ntags: [b]\n---\n\n## Methods\n\n- three\n")

        code, out, _ = self.run_merge()

        self.assertEqual(code, 0)
        body = self.output.read_text().split("---\n", 2)[2]
        self.assertEqual(body, "\n## Intro\n\n- one\n\n## Related\n\n- two\n\n## Methods\n\n- three\n")
        self.assertNotIn("Key Findings", out)

    def test_single_section_body_gets_the_block_at_the_end(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## Key Findings\n\n- x\n\n## Only\n\n- one\n")

        code, _, _ = self.run_merge()

        self.assertEqual(code, 0)
        body = self.output.read_text().split("---\n", 2)[2]
        self.assertEqual(body, "\n## Only\n\n- one\n\n## Key Findings\n\n- x\n")


class KeyFindingsFunctionTests(unittest.TestCase):
    def test_block_takes_the_rule_before_it_and_its_subheadings(self):
        body = "## Intro\n\n- one\n\n---\n\n## Key Findings:\n\n### Metrics\n\n- x\n\n## Next\n\n- two"
        kept, found = msm.extract_key_findings(body)
        self.assertEqual(kept, "## Intro\n\n- one\n\n## Next\n\n- two")
        self.assertEqual(found, ["", "### Metrics", "", "- x", ""])

    def test_body_without_headings_is_untouched_and_gets_the_block_at_the_end(self):
        kept, found = msm.extract_key_findings("just text\n- a bullet")
        self.assertEqual((kept, found), ("just text\n- a bullet", []))
        self.assertEqual(msm.insert_after_first_section("just text\n- a bullet\n", ["## Key Findings", "", "- x"]),
                         "just text\n- a bullet\n\n## Key Findings\n\n- x")

    def test_block_goes_before_the_second_heading(self):
        merged = "## A\n\n- one\n\n## B\n\n- two\n\n## C"
        self.assertEqual(msm.insert_after_first_section(merged, ["## Key Findings", "", "- x"]),
                         "## A\n\n- one\n\n## Key Findings\n\n- x\n\n## B\n\n- two\n\n## C")


class KeyFindingsEdgeTests(MergeCase):
    def test_empty_block_adds_nothing(self):
        self.add("000_A", "---\ntags: [a]\n---\n\n## Intro\n\n- one\n\n## Key Findings\n\n## Related\n\n- two\n")

        code, out, _ = self.run_merge()

        self.assertEqual(code, 0)
        body = self.output.read_text().split("---\n", 2)[2]
        self.assertEqual(body, "\n## Intro\n\n- one\n\n## Related\n\n- two\n")
        self.assertNotIn("Key Findings", body)
        self.assertNotIn("Key Findings:", out)


class FrontmatterTests(unittest.TestCase):
    def test_leading_blank_lines_and_trailing_whitespace_on_the_fence(self):
        fields, body, problem = msm.split_frontmatter("\n\n---  \ntitle: T\n---\nbody\n")
        self.assertIsNone(problem)
        self.assertEqual(fields, {"title": "T"})
        self.assertEqual(body, "body")

    def test_unknown_keys_and_indented_lines_are_ignored(self):
        fields = msm.parse_fields(["author: X", "title: T", "  continued: no", "date: 2026"])
        self.assertEqual(fields, {"title": "T", "date": "2026"})


if __name__ == "__main__":
    unittest.main()
