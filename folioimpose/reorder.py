"""Page-order block reordering API (alias module for the manuscript layer).

The canonical implementation lives in :mod:`folioimpose.manuscript`; this
module exposes it under the workflow-oriented name ``reorder`` and a small
job-level helper so callers can apply one identity-based move in a single
atomic step.
"""

from .manuscript import (
    ANCHOR_AFTER,
    ANCHOR_BEFORE,
    move_block,
    reorder,
    reorder_pages,
    reorder_range,
)

__all__ = [
    "ANCHOR_AFTER",
    "ANCHOR_BEFORE",
    "apply_reorder",
    "move_block",
    "reorder",
    "reorder_pages",
    "reorder_range",
]


def apply_reorder(job, start, end=None, target=None, *, where=ANCHOR_AFTER, **options):
    """Apply a block move to a :class:`~folioimpose.job.Job` atomically.

    Accepts the same call shapes as :meth:`folioimpose.job.Job.reorder_pages`:
    ``(start_id, end_id, target_id)`` or ``(group_ids, target_id)``.
    """
    return job.reorder_pages(start, end, target, where=where, **options)
