#!/usr/bin/env python3
"""
Split a PDF into chunk files for agent processing.

Creates temporary chunk PDFs that can be safely passed to agents without
triggering auto-read of the full document.

The PDF's outline (bookmarks) supplies the boundaries: entries at every level are
collected, one per distinct start page, and adjacent ones are merged until each chunk
holds about MIN_CHUNK_PAGES pages, never more than MAX_CHUNK_PAGES. A PDF with no
usable outline is cut into MAX_CHUNK_PAGES-page runs. Either way every page lands in
exactly one chunk, in order.
"""

import sys
import json
import os
from pypdf import PdfReader, PdfWriter

MIN_CHUNK_PAGES = 4   # target: a chunk keeps absorbing outline sections until it has this many
MAX_CHUNK_PAGES = 15  # hard cap, and the run length when the PDF has no outline


def split_pdf_by_sections(pdf_path, output_dir):
    """
    Split PDF into chunk files.

    Args:
        pdf_path: Path to source PDF
        output_dir: Directory to write chunk PDFs

    Returns:
        Dict with chunk metadata and file paths
    """
    try:
        reader = PdfReader(pdf_path)
        total_pages = len(reader.pages)

        sections = extract_sections(reader)

        # Create output directory
        os.makedirs(output_dir, exist_ok=True)

        # Split into chunk files
        section_files = []
        for i, section in enumerate(sections):
            # File named after the first merged section; the JSON title lists them all
            safe_title = "".join(c for c in section["titles"][0] if c.isalnum() or c in (' ', '-', '_')).strip()
            safe_title = safe_title[:50]  # Limit length
            filename = f"{i:03d}_{safe_title}.pdf"
            output_path = os.path.join(output_dir, filename)

            # Write chunk pages to new PDF
            writer = PdfWriter()
            for page_num in range(section["start_page"], section["end_page"] + 1):
                writer.add_page(reader.pages[page_num])

            with open(output_path, 'wb') as f:
                writer.write(f)

            section_files.append({
                "title": section["title"],
                "start_page": section["start_page"],
                "end_page": section["end_page"],
                "file_path": output_path,
                "page_count": section["end_page"] - section["start_page"] + 1
            })

        return {
            "source_pdf": pdf_path,
            "total_pages": total_pages,
            "section_count": len(section_files),
            "output_dir": output_dir,
            "sections": section_files
        }

    except Exception as e:
        return {
            "error": str(e),
            "sections": []
        }


def extract_sections(reader):
    """Chunk boundaries from the outline, or fixed-size runs when there is none."""
    total_pages = len(reader.pages)

    try:
        outline = reader.outline
    except Exception:
        outline = None  # malformed bookmarks: same as having none

    sections = extract_from_outline(outline, reader) if outline else []
    if not sections:
        return create_default_chunks(total_pages)

    return coalesce(sections)


def extract_from_outline(outline, reader):
    """One section per distinct start page, in page order, from every outline level.

    The first bookmark on a page names the section; pages before the first bookmark
    (title page, abstract) belong to the first section.
    """
    total_pages = len(reader.pages)

    title_by_page = {}
    for title, page_num in walk_outline(outline, reader):
        if 0 <= page_num < total_pages and page_num not in title_by_page:
            title_by_page[page_num] = title

    sections = [{"title": title_by_page[page], "start_page": page, "end_page": None}
                for page in sorted(title_by_page)]

    # Calculate end pages
    for i in range(len(sections) - 1):
        sections[i]["end_page"] = sections[i + 1]["start_page"] - 1

    if sections:
        sections[-1]["end_page"] = total_pages - 1
        sections[0]["start_page"] = 0

    return sections


def walk_outline(outline, reader):
    """Yield (title, page_number) for every resolvable outline entry, depth first."""
    for item in outline:
        if isinstance(item, list):
            yield from walk_outline(item, reader)
            continue
        try:
            page_num = reader.get_destination_page_number(item)
            title = item.title if hasattr(item, 'title') else str(item)
        except Exception:
            continue  # destination cannot be resolved; the rest still split
        if isinstance(title, bytes):
            title = title.decode("utf-8", "replace")  # pypdf keeps an undecodable /Title as bytes
        if isinstance(page_num, int):
            yield str(title), page_num


def coalesce(sections, min_pages=MIN_CHUNK_PAGES, max_pages=MAX_CHUNK_PAGES):
    """Merge adjacent sections into chunks of about min_pages, never more than max_pages.

    Guaranteed: every page from the first section's start to the last section's end
    appears in exactly one chunk, in order, and no chunk exceeds max_pages. min_pages is
    a target: a short chunk can precede a section too long to absorb, and a section
    longer than max_pages is cut into max_pages runs.
    """
    chunks = []
    acc = None

    def close():
        nonlocal acc
        if acc:
            chunks.append(acc)
            acc = None

    for section in sections:
        start, end, title = section["start_page"], section["end_page"], section["title"]
        length = end - start + 1

        if acc and _pages(acc) + length > max_pages:
            close()

        if length > max_pages:
            # Full runs go straight out; the remainder starts the next chunk
            while end - start + 1 > max_pages:
                chunks.append(_chunk(f"{title} (pages {start + 1}-{start + max_pages})", start, start + max_pages - 1))
                start += max_pages
            title = f"{title} (pages {start + 1}-{end + 1})"

        if acc is None:
            acc = _chunk(title, start, end)
        else:
            acc["titles"].append(title)
            acc["end_page"] = end

        if _pages(acc) >= min_pages:
            close()
    close()

    # A short tail joins the chunk before it when that stays within the cap
    if len(chunks) >= 2 and _pages(chunks[-1]) < min_pages and _pages(chunks[-2]) + _pages(chunks[-1]) <= max_pages:
        tail = chunks.pop()
        chunks[-1]["titles"].extend(tail["titles"])
        chunks[-1]["end_page"] = tail["end_page"]

    for chunk in chunks:
        chunk["title"] = ", ".join(chunk["titles"])
    return chunks


def create_default_chunks(total_pages, chunk_size=MAX_CHUNK_PAGES):
    """Create default page-based chunks when no structure detected."""
    sections = []

    for start in range(0, total_pages, chunk_size):
        end = min(start + chunk_size - 1, total_pages - 1)
        chunk = _chunk(f"Pages {start + 1}-{end + 1}", start, end)
        chunk["title"] = chunk["titles"][0]
        sections.append(chunk)

    return sections


def _chunk(title, start, end):
    return {"titles": [title], "start_page": start, "end_page": end}


def _pages(chunk):
    return chunk["end_page"] - chunk["start_page"] + 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(json.dumps({"error": "Usage: split_pdf_by_sections.py <pdf_path> <output_dir>"}))
        sys.exit(1)

    pdf_path = sys.argv[1]
    output_dir = sys.argv[2]

    result = split_pdf_by_sections(pdf_path, output_dir)
    print(json.dumps(result, indent=2))
    sys.exit(1 if "error" in result else 0)
