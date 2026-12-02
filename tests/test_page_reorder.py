"""Tests for the editor-approved consecutive-block reorder feature (FI-02).

The operation is identity-based (logical page IDs), atomic on invalid input,
preserves block/internal and outside relative order, keeps approved printed
folios on their original manuscript pages, and retains sign-offs only for
signatures whose imposed plate positions are unchanged.
"""

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from folioimpose.imposition import Stock
from folioimpose.job import Job
from folioimpose.manuscript import Page, move_block, reorder_pages, reorder_range
from folioimpose.output import export_job, preflight
from folioimpose.proofs import fingerprint

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def read_job(name="field-notes.json"):
    return Job.read(SAMPLES / name)


def page_record(page_id, title=None, width=135, height=200):
    return {
        "id": page_id, "revision": "r1", "title": title or page_id.title(),
        "lines": [f"Artwork for {page_id}"], "width": width, "height": height,
    }


def make_job(page_ids, capacity=8, stock=None):
    pages = tuple(Page.read(page_record(pid)) for pid in page_ids)
    stock = stock or Stock("Mill Test", 425, 301, 12, "long")
    return Job("Reorder fixture", pages, stock, capacity)


def placement_for(job, page_id):
    """Return all current placements of a logical page as dicts."""
    found = []
    for signature in job.layout:
        for sheet in signature.sheets:
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    page = placement.slot.page
                    if page is not None and page.id == page_id:
                        found.append({
                            "signature": signature.number, "sheet": sheet.number,
                            "side": side, "panel": placement.panel,
                            "reading": placement.slot.number, "printed": placement.slot.folio,
                        })
    return found


class BlockReorderOrder(unittest.TestCase):
    def setUp(self):
        self.job = read_job()
        self.original_ids = [p.id for p in self.job.pages]

    def test_range_move_keeps_group_and_outside_relative_order(self):
        new_pages = reorder_range(self.job.pages, "p03", "p05", "p09", where="after")
        ids = [p.id for p in new_pages]
        self.assertEqual(
            ids,
            ["p01", "p02", "p06", "p07", "p08", "p09", "p03", "p04", "p05", "p10", "p11"],
        )
        # The moved block travels as one ordered group.
        self.assertEqual(ids[6:9], ["p03", "p04", "p05"])
        # Every page outside the block keeps its original relative order.
        self.assertEqual(
            [pid for pid in ids if pid not in {"p03", "p04", "p05"}],
            [pid for pid in self.original_ids if pid not in {"p03", "p04", "p05"}],
        )

    def test_before_anchor_and_reversed_endpoints(self):
        # Endpoints may be given in either order: the span normalizes to
        # p03..p05.  Insert immediately before target p02.
        ids = [p.id for p in reorder_range(self.job.pages, "p05", "p03", "p02", where="before")]
        self.assertEqual(
            ids,
            ["p01", "p03", "p04", "p05", "p02", "p06", "p07", "p08", "p09", "p10", "p11"],
        )
        # The same span inserted after p02 lands back in its original place.
        ids = [p.id for p in reorder_range(self.job.pages, "p05", "p03", "p02", where="after")]
        self.assertEqual(
            ids,
            ["p01", "p02", "p03", "p04", "p05", "p06", "p07", "p08", "p09", "p10", "p11"],
        )

    def test_explicit_group_and_dispatcher_forms(self):
        group = ["p07", "p08"]
        via_group = [p.id for p in move_block(self.job.pages, group, "p10", where="after")]
        self.assertEqual(
            via_group,
            ["p01", "p02", "p03", "p04", "p05", "p06", "p09", "p10", "p07", "p08", "p11"],
        )
        via_dispatch_range = [
            p.id for p in reorder_pages(self.job.pages, "p07", "p08", "p10", where="after")
        ]
        self.assertEqual(via_dispatch_range, via_group)
        via_dispatch_group = [
            p.id for p in reorder_pages(self.job.pages, group, "p10", where="after")
        ]
        self.assertEqual(via_dispatch_group, via_group)

    def test_identity_not_position_based(self):
        # IDs are arbitrary stable identities; positions carry no meaning to
        # the move operation beyond current order.
        job = make_job(["alpha", "beta", "gamma", "delta"], capacity=4)
        moved = job.reorder_range("beta", "gamma", "delta", where="after")
        self.assertEqual([p.id for p in moved], ["alpha", "delta", "beta", "gamma"])
        # Moving a block to its existing neighbour is a valid no-op.
        fresh = make_job(["alpha", "beta", "gamma", "delta"], capacity=4)
        unchanged = fresh.reorder_range("alpha", "beta", "gamma", where="before")
        self.assertEqual([p.id for p in unchanged], ["alpha", "beta", "gamma", "delta"])

    def test_noop_adjacent_move_is_valid(self):
        # Block already adjacent to the anchor on the requested side.
        ids = [p.id for p in reorder_range(self.job.pages, "p03", "p04", "p02", where="after")]
        self.assertEqual(ids, self.original_ids)
        ids = [p.id for p in reorder_range(self.job.pages, "p03", "p04", "p05", where="before")]
        self.assertEqual(ids, self.original_ids)


class ReorderValidationAtomic(unittest.TestCase):
    def setUp(self):
        self.job = read_job()
        self.job.sign(1, "Proofreader 1")
        self.job.sign(2, "Proofreader 2")
        self.before_record = self.job.record()
        self.before_active = set(self.job.active)
        self.before_digests = [
            fingerprint(signature) for signature in self.job.layout
        ]

    def assert_untouched(self):
        self.assertEqual(self.job.record(), self.before_record)
        self.assertEqual(set(self.job.active), self.before_active)
        self.assertEqual(
            [fingerprint(signature) for signature in self.job.layout], self.before_digests
        )
        self.assertEqual(len(self.job.history), 2)

    def test_missing_range_and_target_pages_abort_everything(self):
        with self.assertRaisesRegex(ValueError, "Missing logical page"):
            self.job.reorder_range("p01", "p99", "p05")
        self.assert_untouched()
        with self.assertRaisesRegex(ValueError, "Missing target"):
            self.job.reorder_range("p03", "p05", "p42")
        self.assert_untouched()
        with self.assertRaises(ValueError):
            self.job.move_group(["p03", "p99"], "p09")
        self.assert_untouched()

    def test_target_inside_moved_group_aborts_everything(self):
        with self.assertRaisesRegex(ValueError, "inside the moved group"):
            self.job.reorder_range("p03", "p05", "p04")
        self.assert_untouched()
        with self.assertRaisesRegex(ValueError, "inside the moved group"):
            self.job.move_group(["p03", "p04", "p05"], "p05")
        self.assert_untouched()
        # Alias entry points share the guard.
        with self.assertRaises(ValueError):
            self.job.reorder(["p03", "p04"], "p04")
        self.assert_untouched()

    def test_group_must_be_consecutive_and_ordered(self):
        with self.assertRaisesRegex(ValueError, "consecutive range"):
            self.job.move_group(["p03", "p06"], "p09")
        self.assert_untouched()

    def test_invalid_anchor_aborts(self):
        with self.assertRaises(ValueError):
            self.job.reorder_range("p03", "p04", "p09", where="sideways")
        self.assert_untouched()


class SignOffGranularity(unittest.TestCase):
    def test_cross_signature_move_invalidates_only_changed_signatures(self):
        job = read_job()
        first = [job.sign(n, f"Proofreader {n}") for n in (1, 2)]
        d1, d2 = first[0].digest, first[1].digest

        # Move p01,p02 (signature 1) to after p06; signature 1's slots change,
        # signature 2 still holds p09,p10,p11 in slots 1..3 byte-for-byte.
        job.reorder_range("p01", "p02", "p06", where="after")
        self.assertEqual(
            [p.id for p in job.pages],
            ["p03", "p04", "p05", "p06", "p01", "p02", "p07", "p08", "p09", "p10", "p11"],
        )
        self.assertIsNone(job.approval_for(job.layout[0]))
        kept = job.approval_for(job.layout[1])
        self.assertIsNotNone(kept)
        self.assertEqual(kept.digest, d2)
        self.assertEqual(fingerprint(job.layout[1]), d2)
        self.assertEqual([f.signature for f in preflight(job)], [1])

        # Re-sign only the changed signature; the untouched one still releases
        # with its original signed proof and digest.
        job.sign(1, "Proofreader 1")
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                manifest = json.loads(archive.read("manifest.json"))
        rows = manifest["signatures"]
        self.assertEqual([row["signed_by"] for row in rows],
                         ["Proofreader 1", "Proofreader 2"])
        self.assertEqual(rows[1]["layout_sha256"], d2)

    def test_cross_boundary_block_changes_both_adjacent_signatures_but_not_third(self):
        ids = [f"p{i:02d}" for i in range(1, 21)]  # 20 pages -> three 8-page signatures
        job = make_job(ids, capacity=8)
        approvals = [job.sign(n, f"Reader {n}") for n in (1, 2, 3)]
        d3 = approvals[2].digest
        # Move p07,p08 (tail of signature 1) to after p12 (inside signature 2):
        # signatures 1 and 2 change; signature 3 (p17..p20) is untouched.
        job.move_group(["p07", "p08"], "p12", where="after")
        new_ids = [p.id for p in job.pages]
        self.assertEqual(new_ids[10:12], ["p07", "p08"])
        self.assertEqual(new_ids.index("p07"), new_ids.index("p12") + 1)
        # Chunk boundaries: sig1 = positions 1-8, sig2 = 9-16, sig3 = 17-20.
        self.assertEqual(new_ids[:8], ["p01", "p02", "p03", "p04", "p05", "p06", "p09", "p10"])
        self.assertEqual(new_ids[8:16], ["p11", "p12", "p07", "p08", "p13", "p14", "p15", "p16"])
        self.assertEqual(new_ids[16:], ["p17", "p18", "p19", "p20"])
        self.assertIsNone(job.approval_for(job.layout[0]))
        self.assertIsNone(job.approval_for(job.layout[1]))
        kept3 = job.approval_for(job.layout[2])
        self.assertIsNotNone(kept3)
        self.assertEqual(kept3.digest, d3)
        self.assertEqual([f.signature for f in preflight(job)], [1, 2])

    def test_history_and_archived_proofs_remain_immutable(self):
        job = read_job()
        prior = [job.sign(n, f"Proofreader {n}") for n in (1, 2)]
        original_p03 = prior[0].signature.slots[2].page
        job.reorder_range("p03", "p05", "p09", where="after")
        # The signed proof still carries the original page object and number.
        archived_p03 = next(
            pl for sheet in prior[0].signature.sheets
            for side in ("front", "back") for pl in getattr(sheet, side)
            if pl.slot.page is not None and pl.slot.page.id == "p03"
        )
        self.assertEqual(archived_p03.slot.number, 3)
        self.assertEqual(archived_p03.slot.page, original_p03)
        self.assertEqual(len(job.history), 2)


class StablePrintedFolio(unittest.TestCase):
    def test_printed_number_stays_with_original_page(self):
        job = read_job()
        job.reorder_range("p03", "p05", "p09", where="after")
        # p03 now reads at position 7 but keeps approved folio 3.
        self.assertEqual(job.reading_position("p03"), 7)
        self.assertEqual(job.printed_number("p03"), 3)
        placements = placement_for(job, "p03")
        self.assertEqual(len(placements), 1)
        self.assertEqual(placements[0]["reading"], 7)
        self.assertEqual(placements[0]["printed"], 3)
        # Every page keeps a unique stable folio equal to its original ordinal.
        self.assertEqual(
            sorted(job.printed.values()), list(range(1, 12)),
        )

    def test_press_package_prints_stable_folio_and_manifest_records_both_numbers(self):
        job = read_job()
        job.reorder_range("p01", "p02", "p06", where="after")
        job.sign(1, "Proofreader 1")
        job.sign(2, "Proofreader 2")
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                ps = archive.read("imposed.ps").decode("ascii")
        p03 = [
            placement for row in manifest["signatures"]
            for sheet in row["sheets"] for side in ("front", "back")
            for placement in sheet[side] if placement.get("page_id") == "p03"
        ]
        self.assertEqual(len(p03), 1)
        self.assertEqual(p03[0]["logical_page"], 1)   # new reading ordinal
        self.assertEqual(p03[0]["printed_page"], 3)   # approved folio stays
        # The PostScript folio drawn on p03's panel is the stable printed 3.
        self.assertIn("(3) show", ps)
        # The new reading order drives the imposition: p03 now occupies the
        # first-reading slot (signature 1 sheet 1 front right, panel right).
        self.assertEqual(p03[0]["panel"], "right")
        self.assertEqual(p03[0]["binding"], 1)

    def test_reorder_persists_and_round_trips(self):
        job = read_job()
        job.sign(1, "Proofreader 1")
        job.sign(2, "Proofreader 2")
        # In-signature-1 move that leaves signature 2's layout identical.
        job.reorder_range("p01", "p02", "p06", where="after")
        self.assertIsNotNone(job.approval_for(job.layout[1]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reordered.json"
            job.save(path)
            reopened = Job.read(path)
            self.assertEqual([p.id for p in reopened.pages], [p.id for p in job.pages])
            self.assertEqual(reopened.printed_number("p03"), 3)
            self.assertEqual(reopened.record(), job.record())
            # The untouched signature's active sign-off survives save/reopen.
            self.assertIsNotNone(reopened.approval_for(reopened.layout[1]))
            self.assertEqual(reopened.approval_for(reopened.layout[1]).signer, "Proofreader 2")


class V1FixtureCompatibility(unittest.TestCase):
    def test_v1_history_project_reorders_without_losing_unchanged_proof(self):
        job = Job.read(SAMPLES / "field-notes-v1-proof-history.json")
        self.assertEqual(job.pages[2].revision, "r2")
        job.reorder_range("p01", "p02", "p06", where="after")
        # Signature 2 layout is unchanged, so Ivo's active proof remains.
        approval = job.approval_for(job.layout[1])
        self.assertIsNotNone(approval)
        self.assertEqual(approval.signer, "Ivo Proof")
        # Signature 1's current layout changed and had no active proof anyway.
        self.assertIsNone(job.approval_for(job.layout[0]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "v1-reordered.json"
            job.save(path)
            self.assertEqual(Job.read(path).record(), job.record())


if __name__ == "__main__":
    unittest.main()
