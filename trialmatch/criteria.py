"""Eligibility criteria text -> numbered items.

ClinicalTrials.gov gives one markdown-ish block:
    Inclusion Criteria:\n\n* Age 18 or older\n* ...\n  * sub-option\n\nExclusion Criteria:\n\n* ...
TREC (via TrialGPT) gives inclusion and exclusion separately, as blank-line-separated paragraphs.

One line-based parser handles both. Sub-bullets join their parent item, because they are
usually the options of an "any of the following" criterion and only make sense together.
"""

import re

MAX_ITEMS = 30          # per trial, inclusion + exclusion; keeps Matcher calls bounded
MAX_ITEM_CHARS = 600

_HEADER = re.compile(r"^\s*(?:key\s+|main\s+|general\s+)?(inclusion|exclusion)\s+criteria\b[^:\n]*:?\s*$", re.I)
_BULLET = re.compile(r"^(\s*)(?:[*\-•·]|\d{1,2}[.)]|[a-z][.)])\s+(.*)$", re.I)


_ESCAPE = re.compile(r"\\([<>=*_#+.()\[\]~-])")       # markdown escapes: "\\>" -> ">"
_LEAD = re.compile(r"^(?:[*\-•·]\s*)+")                   # stray bullet characters at the start


def _clean(text: str) -> str:
    text = _LEAD.sub("", _ESCAPE.sub(r"\1", text))
    text = re.sub(r"\s+", " ", text).strip(" ;,")
    return text[:MAX_ITEM_CHARS].rstrip() + ("…" if len(text) > MAX_ITEM_CHARS else "")


def _items(lines: list[str]) -> list[str]:
    """Items from one section's lines."""
    bullets = [_BULLET.match(l) for l in lines if l.strip()]
    if any(bullets):
        # Top level is the shallowest bullet indent in this section: some records indent every bullet.
        base = min(len(m.group(1).expandtabs(4)) for m in bullets if m)
        items: list[str] = []
        for line in lines:
            if not line.strip():
                continue
            m = _BULLET.match(line)
            if m and (len(m.group(1).expandtabs(4)) < base + 2 or not items):
                items.append(m.group(2))
            elif m:                                   # indented bullet: an option of the item above
                items[-1] += "; " + m.group(2)
            elif items:                               # wrapped line or trailing note
                items[-1] += " " + line.strip()
            else:                                     # text before the first bullet
                items.append(line.strip())
    else:                                             # TREC style: paragraphs
        items = [p for p in re.split(r"\n\s*\n", "\n".join(lines))]
    out = [_clean(i) for i in items]
    return [i for i in out if len(i) > 3 and not _HEADER.match(i) and i.strip(":")]


def split_sections3(text: str) -> tuple[list[str], list[str], list[str]]:
    """(lines before any header, lines under inclusion headers, lines under exclusion headers)."""
    pre, inc, exc, current = [], [], [], None
    for line in (text or "").replace("\r", "").split("\n"):
        h = _HEADER.match(line)
        if h:
            current = exc if h.group(1).lower() == "exclusion" else inc
            continue
        (current if current is not None else pre).append(line)
    return pre, inc, exc


def split_sections(text: str) -> tuple[list[str], list[str]]:
    """(inclusion lines, exclusion lines). Text before any header counts as inclusion."""
    pre, inc, exc = split_sections3(text)
    return pre + inc, exc


def parse_criteria(text: str) -> tuple[list[str], list[str], int]:
    """One combined criteria block -> (inclusion, exclusion, dropped_count)."""
    inc_lines, exc_lines = split_sections(text)
    return cap(_items(inc_lines), _items(exc_lines))


def parse_trec(inclusion_text: str, exclusion_text: str) -> tuple[list[str], list[str], int]:
    """TrialGPT's pre-split TREC fields -> (inclusion, exclusion, dropped_count)."""
    inc = _items(split_sections(inclusion_text)[0])
    # Multi-cohort trials put a second cohort's "inclusion criteria:" inside the exclusion text.
    # Those lines are another cohort's requirements, not exclusions: drop them.
    pre, _other_cohort, exc_lines = split_sections3(exclusion_text)
    exc = _items(pre + exc_lines)
    return cap(inc, exc)


def cap(inc: list[str], exc: list[str]) -> tuple[list[str], list[str], int]:
    """Keep at most MAX_ITEMS, sharing the room so exclusions are never cut to zero."""
    total = len(inc) + len(exc)
    if total <= MAX_ITEMS:
        return inc, exc, 0
    keep_exc = min(len(exc), max(MAX_ITEMS // 2, MAX_ITEMS - len(inc)))
    keep_inc = MAX_ITEMS - keep_exc
    return inc[:keep_inc], exc[:keep_exc], total - MAX_ITEMS
