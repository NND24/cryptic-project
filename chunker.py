"""Heading-aware Markdown chunker.

Strategy (see README):
  1. Split each article on H2/H3 headings (ignoring '#' inside code fences),
     so a chunk never mixes two unrelated sections.
  2. Greedily merge consecutive small sections up to MAX_WORDS so chunks are
     not too tiny to be useful; split oversized sections on paragraph
     boundaries (code blocks are kept whole).
  3. Prefix every chunk with the article title + "Article URL:" line, so each
     retrieved chunk is self-contained and the model can always cite the URL.
  4. Replace image markdown with its alt text - long attachment URLs add
     tokens but no meaning for embeddings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_WORDS = 250  # ~350-450 tokens per chunk; Gemini File Search caps a chunk at 512 tokens

_IMG_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_HEADING_RE = re.compile(r"^#{2,3}\s+(.*)")


@dataclass
class Chunk:
    index: int
    heading: str
    text: str


def _parse(doc: str) -> tuple[str, str, str]:
    """Split our scraped doc into (title, url, body)."""
    lines = doc.splitlines()
    title = lines[0].lstrip("# ").strip() if lines else ""
    url = ""
    body_start = 1
    for i, line in enumerate(lines[1:6], start=1):
        if line.startswith("Article URL:"):
            url = line.split(":", 1)[1].strip()
        if line.startswith(("Article URL:", "Last updated:")):
            body_start = i + 1
    return title, url, "\n".join(lines[body_start:]).strip()


def _sections(body: str) -> list[tuple[str, str]]:
    """Split body on H2/H3 headings outside code fences -> [(heading, text)]."""
    sections: list[tuple[str, list[str]]] = [("", [])]
    in_code = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else _HEADING_RE.match(line)
        if m:
            sections.append((m.group(1).strip(), [line]))
        else:
            sections[-1][1].append(line)
    return [(h, "\n".join(ls).strip()) for h, ls in sections if "\n".join(ls).strip()]


def _blocks(text: str) -> list[str]:
    """Paragraph blocks, keeping fenced code blocks intact."""
    blocks, cur, in_code = [], [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not line.strip() and not in_code:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _words(text: str) -> int:
    return len(text.split())


def chunk_markdown(doc: str, max_words: int = MAX_WORDS) -> list[Chunk]:
    title, url, body = _parse(doc)
    body = _IMG_RE.sub(lambda m: f"[Image: {m.group(1)}]" if m.group(1) else "", body)

    # 1) split oversized sections into pieces <= max_words
    pieces: list[tuple[str, str]] = []
    for heading, text in _sections(body):
        if _words(text) <= max_words:
            pieces.append((heading, text))
            continue
        buf: list[str] = []
        for block in _blocks(text):
            if buf and _words("\n\n".join(buf + [block])) > max_words:
                pieces.append((heading, "\n\n".join(buf)))
                buf = []
            buf.append(block)
        if buf:
            pieces.append((heading, "\n\n".join(buf)))

    # 2) greedily merge small neighbours
    merged: list[tuple[str, str]] = []
    for heading, text in pieces:
        if merged and _words(merged[-1][1] + text) <= max_words:
            merged[-1] = (merged[-1][0] or heading, merged[-1][1] + "\n\n" + text)
        else:
            merged.append((heading, text))

    header = f"# {title}\nArticle URL: {url}\n"
    return [
        Chunk(i, h, f"{header}\n{t}\n") for i, (h, t) in enumerate(merged or [("", "")])
    ]
