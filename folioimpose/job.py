"""Project state, current proofs and V1 workbench persistence."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile

from .imposition import Stock, plan, trim_fits
from .manuscript import (
    identifier, move_block, original_printed_numbers, read_pages,
    reorder_pages, reorder_range, substitute,
)
from .proofs import Approval, current_approval, fingerprint


def normalize_printed(pages, printed):
    """Validate the stable page-id -> printed-folio map.

    Missing entries default to the page's ordinal in the supplied order, which
    is the approved printed number for a manuscript that has never been moved.
    """
    numbers = original_printed_numbers(pages)
    if printed is None:
        return numbers
    if isinstance(printed, dict):
        entries = printed.items()
    elif isinstance(printed, (list, tuple)):
        entries = (
            (item.get("id"), item.get("number") if isinstance(item, dict) else None)
            for item in printed
        )
    else:
        raise ValueError("Invalid printed page numbers")
    for page_id, number in entries:
        if not isinstance(page_id, str) or page_id not in numbers:
            raise ValueError(f"Printed page number names unknown logical page {page_id!r}")
        if type(number) is not int or isinstance(number, bool) or not 1 <= number <= 9999:
            raise ValueError(f"Invalid printed page number for {page_id}")
        numbers[page_id] = number
    return numbers


def atomic_write(path, payload):
    path = Path(path)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class Job:
    def __init__(self, name, pages, stock, capacity, history=(), active=(), printed=None):
        self.name = identifier(name, "job name")
        self.pages = pages
        self.printed = normalize_printed(pages, printed)
        self.stock, self.capacity = stock, capacity
        self.layout = plan(pages, stock, capacity, self.printed)
        self.history = tuple(history)
        self.active = frozenset(active)
        evidence = {approval.digest for approval in self.history}
        available = {fingerprint(signature) for signature in self.layout}
        if not self.active <= evidence & available:
            raise ValueError("Active approvals must match the current layout and its history")

    @classmethod
    def read(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if type(data["format"]) is not int or data["format"] != 1:
            raise ValueError("Unsupported FolioImpose project format")
        pages = read_pages(data["pages"])
        printed = data.get("printed", data.get("page_numbers", data.get("folios")))
        return cls(
            data["name"], pages, Stock.read(data["stock"]),
            data["capacity"], (Approval.read(item) for item in data["history"]), data["active"],
            printed,
        )

    def record(self):
        return {
            "format": 1, "name": self.name, "pages": [page.record() for page in self.pages],
            "printed": {page.id: self.printed[page.id] for page in self.pages},
            "stock": asdict(self.stock), "capacity": self.capacity,
            "history": [approval.record() for approval in self.history], "active": sorted(self.active),
        }

    def save(self, path):
        atomic_write(path, (json.dumps(self.record(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def replan(self, pages, stock, capacity):
        self.printed = normalize_printed(pages, self.printed)
        layout = plan(pages, stock, capacity, self.printed)
        # Keep only sign-offs whose signature snapshot is still byte-identical
        # to a signed proof.  Signatures whose 版位 actually changed drop out;
        # untouched signatures keep their approval and can still output film.
        active = self.active & {fingerprint(signature) for signature in layout}
        self.pages, self.stock, self.capacity, self.layout, self.active = pages, stock, capacity, layout, active

    def replace_page(self, target, replacement):
        self.replan(substitute(self.pages, target, replacement), self.stock, self.capacity)

    def configure(self, stock, capacity):
        self.replan(self.pages, stock, capacity)

    def printed_number(self, page_id):
        """The stable approved printed folio carried by a manuscript page."""
        try:
            return self.printed[page_id]
        except KeyError:
            raise ValueError(f"Unknown logical page {page_id!r}") from None

    def reading_position(self, page_id):
        """Current 1-based position of a logical page in the reading order."""
        for index, page in enumerate(self.pages, 1):
            if page.id == page_id:
                return index
        raise ValueError(f"Unknown logical page {page_id!r}")

    def reorder_range(self, start_id, end_id, target_id, where="after", **options):
        """Atomically move the consecutive span named by two page IDs.

        Validation and order construction happen in the pure manuscript layer
        first; a missing page or a target inside the moved group raises before
        any page order, layout or sign-off state is touched.
        """
        new_pages = reorder_range(
            self.pages, start_id, end_id, target_id, where=where, **options
        )
        self.replan(new_pages, self.stock, self.capacity)
        return self.pages

    def move_group(self, group_ids, target_id, where="after", **options):
        """Atomically move an explicit consecutive group of page IDs."""
        new_pages = move_block(self.pages, tuple(group_ids), target_id, where=where, **options)
        self.replan(new_pages, self.stock, self.capacity)
        return self.pages

    def reorder_pages(self, start, end=None, target=None, *, where="after", **options):
        """Apply one identity-based block move (range or explicit group).

        Accepts either ``(start_id, end_id, target_id)`` or
        ``(group_ids, target_id)``; see :mod:`folioimpose.manuscript`.
        """
        new_pages = reorder_pages(
            self.pages, start, end, target, where=where, **options
        )
        self.replan(new_pages, self.stock, self.capacity)
        return self.pages

    # Short aliases matching the vocabulary of the page-order proofreading
    # workflow.  All routes share the same atomic validation/commit path.
    reorder = reorder_pages
    move_pages = reorder_pages
    apply_reorder = reorder_pages
    reorder_block = reorder_range
    move_block = move_group

    def sign(self, number, signer):
        if not 1 <= number <= len(self.layout):
            raise ValueError("Unknown signature number")
        signature = self.layout[number - 1]
        if any(not trim_fits(p, signature.stock) for sheet in signature.sheets for p in (*sheet.front, *sheet.back)):
            raise ValueError("Resolve trim violations before signing")
        approval = Approval.sign(signature, signer)
        self.history += (approval,)
        self.active |= {approval.digest}
        return approval

    def approval_for(self, signature):
        if fingerprint(signature) in self.active:
            return current_approval(signature, self.history)
        return None
