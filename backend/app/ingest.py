"""PDF -> chapters -> sections -> passages, using PyMuPDF.

Structure comes from the PDF outline (TOC) when it is a real outline; otherwise
from heading styles (font size / weight of short lines followed by body text);
otherwise from fixed page windows. Text inside figures (diagram labels) and
figure captions are left out of the lesson text.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

MAX_SECTION_WORDS = 2500
MIN_SECTION_WORDS = 60
PASSAGE_WORDS = 160
OCR_LANG = os.environ.get("OCR_LANG", "eng")  # Tesseract language codes, e.g. "eng+deu"
OCR_DPI = int(os.environ.get("OCR_DPI", "300"))
log = logging.getLogger("ingest")

# Entries that tagged ("accessible") PDFs put in the bookmark tree; not an outline.
_STRUCT_TAGS = {
    "structure bookmarks", "document", "article", "part", "sect", "section", "div", "figure", "table",
    "caption", "p", "l", "li", "lbl", "lbody", "span", "story", "artifact", "nonstruct", "textbox",
    "form", "link", "annot", "toc", "toci", "index", "h", "h1", "h2", "h3", "h4", "h5", "h6",
}
_CAPTION = re.compile(r"^(figure|fig\.|table|chart|exhibit)\s*[\dA-Z][\w.\-–]*[.:]?\s", re.I)


@dataclass
class Block:
    page: int  # 1-based
    text: str
    size: float
    bold: bool
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)
    ocr: bool = False

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class ParsedSection:
    title: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def words(self) -> int:
        return sum(b.words for b in self.blocks)


@dataclass
class ParsedChapter:
    title: str
    sections: list[ParsedSection] = field(default_factory=list)


@dataclass
class ParsedPassage:
    page: int
    text: str


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _figure_regions(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Areas covered by images or vector drawings, excluding page-sized backgrounds and thin rules."""
    page_area = abs(page.rect)
    rects = []
    for info in page.get_image_info():
        rects.append(pymupdf.Rect(info["bbox"]))
    try:
        rects.extend(page.cluster_drawings())
    except Exception:  # noqa: BLE001 - very old PyMuPDF or odd drawings
        pass
    return [r for r in rects if r.width > 40 and r.height > 40 and abs(r) < page_area * 0.6]


def _tessdata() -> str | None:
    try:
        return pymupdf.get_tessdata()
    except Exception:  # noqa: BLE001 - Tesseract not installed
        return None


def _needs_ocr(page: pymupdf.Page) -> bool:
    """A scanned page: (almost) no text layer, but an image covering much of the page."""
    if len(page.get_text("text").strip()) >= 20:
        return False
    area = abs(page.rect)
    return any(abs(pymupdf.Rect(i["bbox"]) & page.rect) > area * 0.3 for i in page.get_image_info())


def _page_dict(page: pymupdf.Page, stats: dict) -> dict:
    if _needs_ocr(page):
        tessdata = _tessdata()
        if not tessdata or not shutil.which("tesseract"):
            stats["ocr_missing"] += 1
        else:
            try:
                tp = page.get_textpage_ocr(language=OCR_LANG, dpi=OCR_DPI, full=True, tessdata=tessdata)
                stats["ocr"] += 1
                return page.get_text("dict", textpage=tp, sort=True)
            except Exception:  # noqa: BLE001
                log.exception("OCR failed on page %d", page.number + 1)
    return page.get_text("dict", sort=True)


_WORDLIKE = re.compile(r"^[(\"'“‘]?([A-Za-z][a-z]+|[A-Z]{2,}|[A-Za-z]|\d[\d.,:/%°-]*)[)\"'”’.,;:!?%]*$")


_SHORT_WORDS = set("a i an of to in on is it as at be by or we if no so up do go he me my us am".split())


def _looks_like_ocr_noise(text: str) -> bool:
    """OCR of diagrams and photos yields fragments like 'vena xe se 3" 2 = ='."""
    toks = text.split()
    if not toks:
        return True
    def ok(t: str) -> bool:
        core = re.sub(r"\W", "", t).lower()
        if len(core) <= 2 and core.isalpha() and core not in _SHORT_WORDS:
            return False  # stray letter pairs ("xe", "se") are typical OCR noise
        return bool(_WORDLIKE.match(t))
    good = sum(1 for t in toks if ok(t))
    return good / len(toks) < 0.8 or (len(toks) <= 3 and good < len(toks))


def _size_clusters(sizes: list[float]) -> dict[float, float]:
    """Map each size to its cluster's largest size, merging sizes within ~15% (OCR jitter)."""
    out, group = {}, []
    for sz in sorted(set(sizes)):
        if group and sz - group[0] > group[0] * 0.15:
            out.update({g: group[-1] for g in group})
            group = []
        group.append(sz)
    out.update({g: group[-1] for g in group})
    return out


def _extract_blocks(doc: pymupdf.Document, stats: dict) -> list[Block]:
    blocks: list[Block] = []
    for pno, page in enumerate(doc, start=1):
        ocr_before = stats["ocr"]
        d = _page_dict(page, stats)
        # On an OCR'd page the whole page is an image, so figure regions would swallow all text.
        ocr_page = stats["ocr"] > ocr_before
        figs = [] if ocr_page else _figure_regions(page)
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            lines, sizes, bold_chars, chars = [], Counter(), 0, 0
            for line in b["lines"]:
                if abs(line.get("dir", (1, 0))[1]) > 0.1:  # rotated text: diagram labels
                    continue
                parts = []
                for span in line["spans"]:
                    t = span["text"]
                    parts.append(t)  # keep whitespace spans: OCR emits spaces as their own spans
                    if not t.strip():
                        continue
                    n = len(t.strip())
                    # OCR estimates a size per word from its glyph box; whole points absorb the jitter.
                    sizes[round(span["size"]) if ocr_page else round(span["size"], 1)] += n
                    chars += n
                    if span["flags"] & 16 or "bold" in span["font"].lower():
                        bold_chars += n
                if "".join(parts).strip():
                    lines.append("".join(parts).strip())
            if not lines:
                continue
            text = " ".join(lines)
            text = re.sub(r"(\w)- (\w)", r"\1\2", text)  # de-hyphenate line breaks
            text = re.sub(r"\s+", " ", text).strip()
            rect = pymupdf.Rect(b["bbox"])
            # Short text sitting inside a figure is a diagram label, not prose.
            size = sizes.most_common(1)[0][0]
            if size < 24 and len(text.split()) < 12 and any(f.contains(rect) or (f & rect).get_area() > 0.6 * rect.get_area() for f in figs):
                continue
            if ocr_page and _looks_like_ocr_noise(text):
                continue
            blocks.append(Block(pno, text, size, bold_chars > chars * 0.6, tuple(rect), ocr_page))
    body = _body_size(blocks)
    blocks = [
        b for b in blocks
        if not _CAPTION.match(b.text)                      # figure/table captions
        and not (b.size < body * 0.85 and b.words < 12)    # small-print labels, footnote markers
        and len(re.sub(r"\W", "", b.text)) >= 2            # stray glyphs
        and not (b.words <= 2 and not b.bold and b.size <= body + 0.5)  # loose label fragments
    ]
    return _drop_running_headers(blocks, len(doc))


def _drop_running_headers(blocks: list[Block], pages: int) -> list[Block]:
    """Remove text that repeats on many pages (running headers, footers, page numbers)."""
    page_no = re.compile(r"(page )?[\dA-Z]{0,3}[\-–.]?\d{1,4}", re.I)
    if pages < 4:
        return [b for b in blocks if not page_no.fullmatch(b.text)]
    key = lambda b: re.sub(r"\d+", "#", _norm(b.text))
    counts = Counter()
    for k in {(b.page, key(b)) for b in blocks if len(b.text) < 120}:
        counts[k[1]] += 1
    noisy = {k for k, c in counts.items() if c >= max(3, pages * 0.3)}
    return [b for b in blocks if key(b) not in noisy and not page_no.fullmatch(b.text)]


def _body_size(blocks: list[Block]) -> float:
    c = Counter()
    for b in blocks:
        c[b.size] += len(b.text)
    return c.most_common(1)[0][0] if c else 10.0


def _is_heading_like(b: Block) -> bool:
    return (
        len(b.text) <= 100 and b.words <= 14 and not b.text.endswith((".", ",", ";", ":"))
        and (b.text[:1].isupper() or b.text[:1].isdigit())
        and re.search(r"[A-Za-z]{3}", b.text) is not None
    )


def _real_toc(doc: pymupdf.Document) -> list[tuple[int, str, int]]:
    toc = [(lvl, title.strip(), page) for lvl, title, page in doc.get_toc(simple=True)]
    good = [
        t for t in toc
        if t[2] >= 1 and t[1] and _norm(t[1]) not in _STRUCT_TAGS
        and not re.fullmatch(r"[\d\s.\-–]+", t[1]) and re.search(r"[A-Za-z]{3}", t[1])
    ]
    # A tag tree, not an outline: structural names, sentence-like "titles", or titles repeated over and over.
    if len(toc) < 2 or len(good) < len(toc) * 0.6:
        return []
    if any(_norm(t) == "structure bookmarks" for _, t, _ in toc):
        return []
    sentence_like = sum(1 for _, t, _ in good if len(t) > 80 or t.rstrip().endswith((".", ",", ";")))
    if sentence_like > len(good) * 0.2:
        return []
    if max(Counter(_norm(t) for _, t, _ in good).values()) > 3:
        return []
    return good


def _headings_from_toc(doc: pymupdf.Document, blocks: list[Block]) -> list[tuple[int, str, int]]:
    toc = _real_toc(doc)
    if len(toc) < 2:
        return []
    top = min(l for l, _, _ in toc)
    # If the outline only has one level-1 entry (e.g. the book title), go a level deeper.
    if sum(1 for l, _, _ in toc if l == top) == 1 and any(l == top + 1 for l, _, _ in toc):
        toc = [t for t in toc if t[0] > top]
        top += 1
    toc = [(l - top + 1, t, p) for l, t, p in toc if l - top + 1 <= 2]

    out, cursor = [], 0
    for lvl, title, page in toc:
        nt = _norm(title)
        idx = None
        for i in range(cursor, len(blocks)):
            if blocks[i].page > page + 1:
                break
            if blocks[i].page >= page and nt and (
                _norm(blocks[i].text).startswith(nt[:40]) or nt.startswith(_norm(blocks[i].text)[:40] or "\0")
            ):
                idx = i
                break
        if idx is None:  # fall back to the first block on that page
            idx = next((i for i in range(cursor, len(blocks)) if blocks[i].page >= page), None)
        if idx is None:
            continue
        out.append((lvl, title, idx))
        cursor = idx
    return out


def _headings_from_fonts(blocks: list[Block]) -> tuple[list[tuple[int, str, int]], str | None]:
    """Find headings by style. Returns (headings, document title if one stands out)."""
    body = _body_size(blocks)

    def followed_by_prose(i: int) -> bool:
        nxt = blocks[i + 1] if i + 1 < len(blocks) else None
        if nxt is None:
            return False
        if abs(nxt.size - body) <= 1 and nxt.words >= 12:
            return True
        # A chapter heading followed directly by a smaller section heading.
        return _is_heading_like(nxt) and nxt.size < blocks[i].size and followed_by_prose(i + 1)

    cands = [
        (i, b) for i, b in enumerate(blocks)
        if _is_heading_like(b) and (b.size >= body * 1.1 or (b.bold and b.size >= body))
    ]
    styled = [(i, b) for i, b in cands if followed_by_prose(i)]
    # Scanned (OCR) text has estimated sizes and no weight: cluster nearby sizes into one style.
    cluster = _size_clusters([b.size for _, b in cands if b.ocr])
    style = lambda b: (round(cluster[b.size]), False) if b.ocr else (round(b.size), b.bold)
    counts = Counter(style(b) for _, b in styled)
    # A style used once is a title or a one-off; recurring styles are heading levels.
    tiers = sorted((s for s, c in counts.items() if c >= 2), key=lambda s: (-s[0], not s[1]))[:2]
    big = [b for _, b in cands if not tiers or round(b.size) > tiers[0][0]]
    doc_title = max(big, key=lambda b: b.size).text if big else None
    if not tiers:
        return [], doc_title
    level = {tiers[0]: 1}
    if len(tiers) > 1:
        level[tiers[1]] = 2
    heads = [(level[style(b)], b.text, i) for i, b in styled if style(b) in level]
    if len(tiers) == 1:  # one heading level: these are sections of a single chapter
        heads = [(2, t, i) for _, t, i in heads]
    return heads, doc_title


def _windowed(blocks: list[Block], pages: int) -> list[ParsedChapter]:
    chapters = []
    per_ch = 10
    for start in range(1, pages + 1, per_ch):
        end = min(start + per_ch - 1, pages)
        ch = ParsedChapter(f"Pages {start}–{end}")
        for s in range(start, end + 1, 3):
            e = min(s + 2, end)
            sec = ParsedSection(f"Pages {s}–{e}", [b for b in blocks if s <= b.page <= e])
            if sec.blocks:
                ch.sections.append(sec)
        if ch.sections:
            chapters.append(ch)
    return chapters


def _build(blocks: list[Block], headings: list[tuple[int, str, int]], default_chapter: str) -> list[ParsedChapter]:
    starts = {idx: (lvl, title) for lvl, title, idx in headings}
    chapters: list[ParsedChapter] = []
    cur_ch: ParsedChapter | None = None
    cur_sec: ParsedSection | None = None
    for i, b in enumerate(blocks):
        if i in starts:
            lvl, title = starts[i]
            if lvl == 1:
                cur_ch = ParsedChapter(title)
                chapters.append(cur_ch)
                cur_sec = ParsedSection(title)
                cur_ch.sections.append(cur_sec)
            else:
                if cur_ch is None:
                    cur_ch = ParsedChapter(default_chapter)
                    chapters.append(cur_ch)
                cur_sec = ParsedSection(title)
                cur_ch.sections.append(cur_sec)
            if _norm(b.text) == _norm(title) or _is_heading_like(b):
                continue  # don't repeat the heading inside the body
        if cur_ch is None:
            cur_ch = ParsedChapter(default_chapter)
            chapters.append(cur_ch)
        if cur_sec is None:
            cur_sec = ParsedSection("Introduction")
            cur_ch.sections.append(cur_sec)
        cur_sec.blocks.append(b)
    return chapters


def _normalize_sizes(chapters: list[ParsedChapter]) -> list[ParsedChapter]:
    out = []
    for ch in chapters:
        secs: list[ParsedSection] = []
        for s in ch.sections:
            if not s.blocks:
                continue
            # Merge tiny sections (often a chapter's lead-in paragraph) into the next one.
            if secs and secs[-1].words < MIN_SECTION_WORDS:
                prev = secs.pop()
                s = ParsedSection(s.title if prev.words < 15 else prev.title, prev.blocks + s.blocks)
            # Split oversized sections.
            if s.words > MAX_SECTION_WORDS:
                part, n, words = ParsedSection(s.title), 1, 0
                for b in s.blocks:
                    part.blocks.append(b)
                    words += b.words
                    if words >= MAX_SECTION_WORDS * 0.8:
                        part.title = f"{s.title} (part {n})"
                        secs.append(part)
                        n += 1
                        part, words = ParsedSection(s.title), 0
                if part.blocks:
                    part.title = f"{s.title} (part {n})" if n > 1 else s.title
                    secs.append(part)
            else:
                secs.append(s)
        secs = [s for s in secs if s.words >= 15]
        if secs:
            out.append(ParsedChapter(ch.title, secs))
    return out


def passages_for(section: ParsedSection) -> list[ParsedPassage]:
    out: list[ParsedPassage] = []
    buf: list[str] = []
    page = None
    for b in section.blocks:
        if page is None:
            page = b.page
        buf.append(b.text)
        if sum(len(t.split()) for t in buf) >= PASSAGE_WORDS:
            out.append(ParsedPassage(page, "\n".join(buf)))
            buf, page = [], None
    if buf:
        if out and sum(len(t.split()) for t in buf) < PASSAGE_WORDS / 3:
            out[-1].text += "\n" + "\n".join(buf)
        else:
            out.append(ParsedPassage(page, "\n".join(buf)))
    return out


def parse_pdf(path: str) -> tuple[str, int, list[ParsedChapter], int]:
    """Returns (title, page count, chapters, number of pages read with OCR)."""
    doc = pymupdf.open(path)
    meta_title = ((doc.metadata or {}).get("title") or "").strip()
    stats = {"ocr": 0, "ocr_missing": 0}
    blocks = _extract_blocks(doc, stats)
    if not blocks:
        if stats["ocr_missing"]:
            raise ValueError("This PDF is scanned images and Tesseract is not installed "
                             "(macOS: brew install tesseract), so its text can't be read.")
        raise ValueError("No readable text found in this PDF.")
    headings = _headings_from_toc(doc, blocks)
    font_title = None
    if not headings:
        headings, font_title = _headings_from_fonts(blocks)
    title = font_title or meta_title
    chapters = _normalize_sizes(_build(blocks, headings, title or "Contents")) if headings else []
    if not chapters or (len(chapters) == 1 and len(chapters[0].sections) == 1 and len(doc) > 6):
        chapters = _windowed(blocks, len(doc))
    return title, len(doc), chapters, stats["ocr"]
