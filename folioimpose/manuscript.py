"""Stable logical page order and editor-approved replacement material."""

from dataclasses import dataclass, replace


def identifier(value, label):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"Invalid {label}")
    return value


def printable(value, label):
    if not isinstance(value, str) or not value.strip() or not value.isascii() or not value.isprintable():
        raise ValueError(f"{label} must be nonempty printable ASCII")
    return value


def dimension(value, label):
    if type(value) is not int or not 1 <= value <= 4000:
        raise ValueError(f"{label} must be an integer in 1..4000 mm")
    return value


@dataclass(frozen=True)
class Page:
    id: str
    revision: str
    title: str
    lines: tuple[str, ...]
    width: int
    height: int

    @classmethod
    def read(cls, data):
        lines = data["lines"]
        if not isinstance(lines, list) or len(lines) > 8:
            raise ValueError("Page artwork must have up to eight text lines")
        return cls(
            identifier(data["id"], "page ID"),
            identifier(data["revision"], "page revision"),
            printable(data["title"], "Page title"),
            tuple(printable(line, "Artwork line") for line in lines),
            dimension(data["width"], "Trim width"),
            dimension(data["height"], "Trim height"),
        )

    def record(self):
        return {
            "id": self.id, "revision": self.revision, "title": self.title,
            "lines": list(self.lines), "width": self.width, "height": self.height,
        }


def read_pages(records):
    if not isinstance(records, list) or not records:
        raise ValueError("A manuscript needs at least one logical page")
    pages = tuple(Page.read(record) for record in records)
    if len({page.id for page in pages}) != len(pages):
        raise ValueError("Logical page IDs must be unique")
    return pages


def substitute(pages, target, replacement):
    if target != replacement.id:
        raise ValueError("Replacement must name the selected logical page")
    for index, page in enumerate(pages):
        if page.id == target:
            if page == replacement:
                return pages
            if page.revision == replacement.revision:
                raise ValueError("Changed artwork needs a new revision")
            return pages[:index] + (replace(replacement, id=page.id),) + pages[index + 1:]
    raise ValueError(f"No logical page {target}")


# ---------------------------------------------------------------------------
# Editor-approved block reordering
#
# A reorder moves one *consecutive* block of the current reading order.
# Both the moved range and the anchor target are identified by stable logical
# page IDs (Page.id), never by positional index.  The block keeps its internal
# order and every page outside the block keeps its relative order.  The whole
# operation is pure: validation raises before any caller state is touched.
# ---------------------------------------------------------------------------

ANCHOR_BEFORE = "before"
ANCHOR_AFTER = "after"
_ANCHOR_ALIASES = {
    "before": ANCHOR_BEFORE, "pre": ANCHOR_BEFORE, "front": ANCHOR_BEFORE,
    "left": ANCHOR_BEFORE, "prior": ANCHOR_BEFORE,
    "after": ANCHOR_AFTER, "post": ANCHOR_AFTER, "behind": ANCHOR_AFTER,
    "right": ANCHOR_AFTER, "next": ANCHOR_AFTER,
}


def resolve_anchor(where=ANCHOR_AFTER, position=None, anchor=None):
    """Normalize an anchor side to ``"before"`` or ``"after"``."""
    choice = where if where is not None else (position if position is not None else anchor)
    if choice is None:
        return ANCHOR_AFTER
    if not isinstance(choice, str):
        raise ValueError("Move anchor must be 'before' or 'after' the target page")
    normalized = _ANCHOR_ALIASES.get(choice.strip().lower())
    if normalized is None:
        raise ValueError("Move anchor must be 'before' or 'after' the target page")
    return normalized


def page_positions(pages):
    positions = {}
    for index, page in enumerate(pages):
        if page.id in positions:
            raise ValueError(f"Logical page IDs must be unique: {page.id}")
        positions[page.id] = index
    return positions


def original_printed_numbers(pages):
    """The approved printed folio of each manuscript page is its original ordinal."""
    return {page.id: index + 1 for index, page in enumerate(pages)}


def _insert_block(pages, lo, hi, block, target_id, side):
    remaining = pages[:lo] + pages[hi + 1:]
    try:
        target_index = next(index for index, page in enumerate(remaining) if page.id == target_id)
    except StopIteration:
        raise ValueError(f"Missing target logical page: {target_id!r}") from None
    insert_at = target_index if side == ANCHOR_BEFORE else target_index + 1
    return remaining[:insert_at] + tuple(block) + remaining[insert_at:]


def reorder_range(pages, start_id, end_id, target_id, where=ANCHOR_AFTER, *,
                  position=None, anchor=None):
    """Move the consecutive span ``start_id..end_id`` next to ``target_id``.

    ``start_id`` and ``end_id`` name the two ends of the moved range; the
    span is normalized by current position so the endpoints may be given in
    either order.  ``where`` selects insertion immediately ``"before"`` or
    ``"after"`` the target in the order left after removing the block.

    Raises ``ValueError`` for unknown identities, a target that lies inside
    the moved range, or an invalid anchor.  Returns the new page tuple; the
    input tuple is never modified.
    """
    side = resolve_anchor(where, position, anchor)
    positions = page_positions(pages)
    for label, page_id in (("range start", start_id), ("range end", end_id)):
        if not isinstance(page_id, str) or page_id not in positions:
            raise ValueError(f"Missing logical page for move range {label}: {page_id!r}")
    if not isinstance(target_id, str) or target_id not in positions:
        raise ValueError(f"Missing target page: {target_id!r} (no such logical page)")
    lo, hi = sorted((positions[start_id], positions[end_id]))
    block = pages[lo:hi + 1]
    if any(page.id == target_id for page in block):
        raise ValueError(f"Target page {target_id!r} is inside the moved group")
    return _insert_block(pages, lo, hi, block, target_id, side)


def move_block(pages, group, target_id, where=ANCHOR_AFTER, *,
               position=None, anchor=None):
    """Move an explicit ordered group of page IDs that is one consecutive run.

    ``group`` is the block's page IDs in their current reading order.  It
    must match a consecutive span of ``pages`` exactly (same identities and
    order); the group's internal order is then preserved verbatim.
    """
    side = resolve_anchor(where, position, anchor)
    if not isinstance(group, (list, tuple)) or not group:
        raise ValueError("Moved group must be a non-empty sequence of logical page IDs")
    if any(not isinstance(page_id, str) for page_id in group):
        raise ValueError("Moved group must contain logical page IDs")
    positions = page_positions(pages)
    missing = [page_id for page_id in group if page_id not in positions]
    if missing:
        raise ValueError("Missing logical page(s) in moved group: " + ", ".join(map(repr, missing)))
    if len(set(group)) != len(group):
        raise ValueError("Moved group contains a repeated logical page")
    if not isinstance(target_id, str) or target_id not in positions:
        raise ValueError(f"Missing target page: {target_id!r} (no such logical page)")
    group_set = set(group)
    if target_id in group_set:
        raise ValueError(f"Target page {target_id!r} is inside the moved group")
    start = positions[group[0]]
    span = tuple(page.id for page in pages[start:start + len(group)])
    if tuple(group) != span:
        raise ValueError(
            "Moved group must be one consecutive range in the current page order "
            "with its existing internal order"
        )
    lo, hi = start, start + len(group) - 1
    return _insert_block(pages, lo, hi, pages[lo:hi + 1], target_id, side)


def reorder_pages(pages, start, end=None, target=None, *, where=ANCHOR_AFTER, **options):
    """Dispatcher accepting either call shape used for a block move.

    * ``reorder_pages(pages, start_id, end_id, target_id, where=...)`` for a
      range named by its endpoints;
    * ``reorder_pages(pages, group_ids, target_id, where=...)`` for an
      explicit consecutive group.
    """
    if isinstance(start, (list, tuple)):
        group = tuple(start)
        anchor_id = end if end is not None else target
        if anchor_id is None:
            raise ValueError("A block move needs a target logical page ID")
        return move_block(pages, group, anchor_id, where=where, **options)
    if end is None or target is None:
        raise ValueError(
            "reorder_pages needs (start_id, end_id, target_id) "
            "or (group_ids, target_id)"
        )
    return reorder_range(pages, start, end, target, where=where, **options)


# Short name used by the page-order proofreading workflow.
reorder = reorder_pages
