"""Identity-based consecutive-block reordering for page-order proofreading.

The editor-approved move is expressed entirely with stable logical page
identities (``Page.id``): a consecutive moved range (its two end identities,
or the explicit ordered group) and an anchor target identity with a before/
after side.  The operations in this module are pure and atomic-by-
construction: validation runs before a new order is returned, so a missing
page or a target inside the moved group leaves every existing order and
sign-off untouched.
"""

from .manuscript import (
    ANCHOR_AFTER,
    ANCHOR_BEFORE,
    move_block,
    page_positions,
    reorder,
    reorder_pages,
    reorder_range,
    resolve_anchor,
)

__all__ = [
    "ANCHOR_AFTER",
    "ANCHOR_BEFORE",
    "move_block",
    "page_positions",
    "reorder",
    "reorder_pages",
    "reorder_range",
    "resolve_anchor",
]
