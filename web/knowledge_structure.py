"""Extractive Markdown hierarchy. Summaries are routing hints, chunks are source text."""
import re

VERSION = 1
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+)$")
_UNDERLINE = re.compile(r"^ {0,3}(={3,}|-{3,})[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_OVERVIEW = re.compile(r"overview|introduction|features?|about|简介|概述|功能|特性", re.I)
_LIMIT = 440


def _segments(text, *, code=False):
    """Keep the old paragraph splitter for unstructured text, avoiding vector churn."""
    start = 0
    while start < len(text):
        end = min(start + _LIMIT, len(text))
        if end < len(text):
            for sep in (("\n",) if code else ("\n\n", "\n", "。", ". ", " ")):
                cut = text.rfind(sep, start + (1 if code else 270), end)
                if cut != -1:
                    end = cut + len(sep)
                    break
        body = text[start:end].strip()
        if body:
            yield body
        if end == len(text):
            break
        start = end if code else end - 36


def _sections(text):
    """Recognize ATX and Setext headings only outside fenced code."""
    lines = text.splitlines(keepends=True)
    path, blocks, fence = [], [], None
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        marker = _FENCE.match(line)
        if fence:
            blocks.append(("code", line))
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            blocks.append(("code", line))
            continue
        heading = _HEADING.match(line)
        underline = (i < len(lines) and line.strip() and len(line) < 180
                     and _UNDERLINE.match(lines[i]))
        if heading:
            level = len(heading[1])
            title = re.sub(r"[ \t]+#+$", "", heading[2]).strip()
        elif underline:
            level = 1 if underline[1][0] == "=" else 2
            title = line.strip()
            line += lines[i]
            i += 1
        else:
            blocks.append(("text", line))
            continue
        if blocks:
            yield " › ".join(t for _, t in path), blocks
            blocks = []
        path = [(n, t) for n, t in path if n < level]
        path.append((level, title[:100]))
        blocks.append(("heading", line))
    if blocks:
        yield " › ".join(t for _, t in path), blocks


def _extract(blocks):
    lines = [line.strip() for kind, line in blocks if kind == "text" and line.strip()]
    prose = [s for s in lines if len(s) >= 10 and not s.startswith(("|", "http", "[!"))]
    if not lines:
        lines = [s.strip() for k, s in blocks if s.strip() and not _FENCE.match(s)]
    return " ".join((prose or lines)[:3])[:220].strip()


def _chunk_blocks(blocks):
    text = "".join(s for _, s in blocks)
    has_code = any(k == "code" for k, _ in blocks)
    if not has_code or len(text) <= _LIMIT:
        label = "text" if not has_code else ("code" if all(k == "code" for k, _ in blocks) else "mixed")
        for body in _segments(text):
            yield label, body
        return
    pending = []
    mode = None
    for kind, line in blocks:
        label = "code" if kind == "code" else "text"
        if mode and mode != label:
            for body in _segments("".join(pending), code=mode == "code"):
                yield mode, body
            pending.clear()
        mode = label
        pending.append(line)
    for body in _segments("".join(pending), code=mode == "code"):
        yield mode, body


def document(text):
    excerpts, chunks = [], []
    for section, blocks in _sections(text):
        summary = _extract(blocks)
        if summary:
            rank = 0 if not section or _OVERVIEW.search(section) else 1
            excerpts.append((rank, summary))
        for label, body in _chunk_blocks(blocks):
            chunks.append(dict(section=section, section_summary=summary, block_type=label, body=body))
    excerpts.sort(key=lambda pair: pair[0])
    return "\n".join(dict.fromkeys(s for _, s in excerpts))[:600], chunks


def project(summaries):
    """Prefer concise project descriptions, retain room for README and topics."""
    sources = dict(summaries)
    sizes = {"intro": 220, "meta": 140, "readme": 300, "topics": 120,
             "website": 140, "discovery": 120, "release": 90}
    parts = [sources[k][:n] for k, n in sizes.items() if sources.get(k)]
    parts.extend(v[:120] for k, v in sorted(sources.items()) if k not in sizes and v)
    return "\n".join(dict.fromkeys(parts))[:900]
