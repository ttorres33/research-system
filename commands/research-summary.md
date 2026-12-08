---
name: research-summary
description: Generate a summary for a single PDF research paper
allowed-tools: [Read, Write, Bash, Task]
---

# Research Summary Command

Generate a summary for a single PDF research paper, with intelligent handling of large PDFs.

## Usage

This command takes a PDF path and generates a summary in the appropriate Notes/ folder, automatically handling large PDFs by splitting them into sections.

## Steps

### 1. Get PDF Path

1. **Prompt user for PDF path** if not provided in command arguments
2. Verify the file exists and is a PDF
3. Extract the parent directory structure to determine topic and paths
   - Example: `~/Research/AI & Productivity/Sources/paper.pdf`
   - Topic: `AI & Productivity`
   - Notes path: `~/Research/AI & Productivity/Notes/paper.md`

### 2. Check if Summary Already Exists

1. Determine summary path: same as PDF but in `Notes/` folder instead of `Sources/` and `.md` extension
2. If summary already exists:
   - Ask user if they want to regenerate it
   - If no, exit with message showing existing summary path
   - If yes, continue (will overwrite)

### 3. Decide Whether to Split

**Check the plugin's Python environment first:** run `sh ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/env_status.sh`. If it doesn't print `ready`, show the user its message and stop.

1. **Check the PDF:**
   - Run: `~/.claude/research-system-config/venv/bin/python ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/check_pdf_split.py "$pdf_path"`
   - Prints `{"pages": N, "bytes": B, "split": true|false, "reason": "..."}`. A PDF is split when it has more than 40 pages, or is 20 MB or larger (the Read tool refuses larger files); otherwise one agent reads it whole
   - An `error` key means the file could not be opened: stop and show it

2. **Split if needed:**
   - If `split` is true:
     - Generate unique timestamp: `date +%s`
     - Create temp directory: `/tmp/research-sections-$timestamp`
     - Run: `~/.claude/research-system-config/venv/bin/python ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/split_pdf_by_sections.py "$pdf_path" "/tmp/research-sections-$timestamp"`
     - This splits the PDF into chunks of about 4-15 pages along its outline (000_Introduction.pdf, 001_Methods.pdf, etc.), or 15-page runs when it has no outline. Each chunk's `title` in the JSON output lists the sections it covers
     - Set `sections_dir = "/tmp/research-sections-{timestamp}"`
     - Inform user: "Large PDF detected ({reason}). Splitting into sections for processing..."
   - Else (`split` is false):
     - Set `sections_dir = null` (not needed)
     - Inform user: "Processing PDF..."

### 4. Generate Summary

**For large PDFs (sections_dir is set):**
1. List all section PDF files in `sections_dir`, sorted numerically
2. Create temp summaries directory: `/tmp/research-summaries-{timestamp}`
3. For each section PDF, spawn a research-summarizer agent IN PARALLEL:
   - Use the Agent tool (named Task in older Claude Code releases) with subagent_type="research-system:research-summarizer"
   - Pass section PDF path: `{sections_dir}/00X_SectionName.pdf`
   - Pass output path: `/tmp/research-summaries-{timestamp}/00X_SectionName.md` (same name as the PDF, `.md` extension; the merge below matches them by name)
4. Wait for all agents to complete
5. Merge the section summaries into the Notes file. Write all three paths out in full (each bash call starts a fresh shell, so do not rely on shell variables between steps):
   ```bash
   ~/.claude/research-system-config/venv/bin/python ${CLAUDE_PLUGIN_ROOT}/scripts/utilities/merge_section_summaries.py "/tmp/research-sections-[timestamp]" "/tmp/research-summaries-[timestamp]" "[output_path]"
   ```
   Python writes the header (tags shared by the most sections, title and date from the first section that has them), appends the section bodies in order with their frontmatter removed, and moves every chunk's `## Key Findings` block into one block after the first section. Do not strip frontmatter or concatenate the files by hand.
   - Exit code 2 with `missing summary for` / `is empty` / `cannot read` lines names each section whose summary is missing, empty or unreadable; nothing was written. Re-run those sections' agents and call the merge again
   - Exit code 1 means nothing could be merged; report the summary as failed
   - A `warning:` line names a section the agent wrote without frontmatter; its text is kept whole, so the merged file is still complete
6. Cleanup temp summaries: `rm -rf "/tmp/research-summaries-{timestamp}"`

**For small PDFs (sections_dir is null):**
1. Spawn single research-summarizer agent:
   - Use the Agent tool with subagent_type="research-system:research-summarizer"
   - Pass PDF path
   - Pass output path directly to Notes/ folder (no temp file needed)
2. Wait for agent to complete
3. Agent will create the summary file with frontmatter (tags, title, date) and content all in one file

### 5. Cleanup Temporary Files

1. If section directory was created (large PDF):
   - Run: `rm -rf "/tmp/research-sections-{timestamp}"`
   - Inform user: "Cleaned up temporary section files"

### 6. Report Results

Inform user:
- "✓ Summary generated successfully"
- "Location: {summary_path}"
- Show link to summary file

## Error Handling

- **PDF not found**: Show clear error with provided path
- **PDF is not readable**: Show error suggesting permissions check
- **`check_pdf_split.py` or `split_pdf_by_sections.py` fails**: Show error output from the script (the JSON has an `error` field and the exit code is 1), suggest checking PDF format
- **`merge_section_summaries.py` exits 2**: a section's summary is missing, empty or unreadable (the message names it); re-run that section's agent and merge again. Exit 1 means nothing could be merged; report the summary as failed
- **Agent fails**: Show agent error, suggest retrying or checking PDF content
- **Permission errors**: Show clear error with file path

## Example Usage

```bash
# Command invocation
/research-summary ~/Research/AI & Productivity/Sources/large-paper.pdf

# Output:
# Large PDF detected (57 pages, 2.3 MB: more than 40 pages). Splitting into sections for processing...
# Generating summary using research-summarizer agent...
# Cleaned up temporary section files
# ✓ Summary generated successfully
# Location: ~/Research/AI & Productivity/Notes/large-paper.md
```

## Notes

- This command is useful for immediate one-off summarization outside the queue workflow
- PDFs with more than 40 pages, or of 20 MB and over, are split into chunks of about 4-15 pages; the Read tool hands an agent the whole file in one call, so this is what bounds each agent's reading
- The same research-summarizer agent is used as in the automated digest workflow
- Temporary section files are always cleaned up after processing
