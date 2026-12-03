import re

_ID_RE = re.compile(r"\[ID:\s*\d+\]")
_HEAD_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$")


def strip_citations(text: str) -> str:
    return _ID_RE.sub("", text or "").strip()


def _chapter(content: str) -> str:
    for line in (content or "").splitlines():
        m = _HEAD_RE.match(line)
        if m:
            return m.group(1).strip()
    return ""


def _page(c: dict):
    pos = c.get("positions")
    if isinstance(pos, list) and pos:
        first = pos[0]
        if isinstance(first, (list, tuple)) and first:
            try:
                return int(first[0])
            except (TypeError, ValueError):
                return None
    try:
        return int(c["page"]) if c.get("page") is not None else None
    except (TypeError, ValueError, KeyError):
        return None


def build_source(chunks: list[dict], name_map: dict) -> str:
    if not chunks:
        return ""
    c = chunks[0]
    doc_id = c.get("document_id") or c.get("doc_id")
    name = (
        name_map.get(doc_id)
        or c.get("document_keyword")
        or c.get("document_name")
        or "文档"
    )
    content = c.get("content") or c.get("content_with_weight") or ""
    chapter = _chapter(content) or "正文"
    page = _page(c)
    seg = "《%s》· %s" % (name, chapter)
    if page:
        seg += " · 第%d页" % page
    seg += " · 片段1"
    return "—— 来源：" + seg