"""Calibration of candidate ranking, dossier validity and late filings.

Covers the rules that background filing must never move the principal license,
prepared dossiers survive filing-only releases while rule changes still
invalidate them, retries return one result, and retrieval stays fast.
"""
from concurrent.futures import ThreadPoolExecutor
import time
import unittest

from service.domain import desk
from tests.test_cycle import EvidenceCase


def license_row(document, box, window, *, kind="license", heading="归卷登记",
                quotation="归卷流水，不涉授权范围调整。"):
    return {
        "operation": "upsert", "scope": "published", "starts": 10, "until": 100,
        "document": document,
        "record": {
            "heading": heading, "quotation": quotation,
            "negative": "N48-12", "journal": "river-post", "edition": "anniversary-65",
            "pages": [4, 8], "placement": box, "print_days": window,
            "kind": kind, "credit": "《河埠报》旧照库 / 郑禾",
        },
    }


class CandidateCalibrationTests(EvidenceCase):
    def covering_license(self, document, box, window, **changes):
        return license_row(document, box, window, kind="license",
                           heading="旧码头 周年 授权", quotation="旧码头 周年 再刊授权。", **changes)

    def publish_rows(self, edition, rows):
        shelf = self.sample["request"]["shelf"]
        with self.app.storage.connection() as conn:
            generation = conn.execute(
                "SELECT generation FROM live_shelf WHERE id=?", (shelf,)).fetchone()[0]
        body = {"shelf": shelf, "edition": edition, "expected_generation": generation, "rows": rows}
        staged = self.action("stage", body)
        self.assertEqual(staged["accepted"], len(rows), staged)
        self.publish(body)

    def test_tighter_license_is_principal_with_four_edge_clearance(self):
        self.seed()
        # A (bulletin-1) box 100,50,180x150 window 10 days. B fully covers the
        # requested frame with a smaller area and a narrower window.
        tighter = self.covering_license(
            "license-b", {"left": 110, "top": 70, "width": 120, "height": 100}, [28, 33])
        self.publish_rows("tighter-edition", [tighter])
        found = self.find()["decision"]
        self.assertEqual(found["license_box"], {"left": 110, "top": 70, "width": 120, "height": 100})
        self.assertEqual(found["clearance_mm"], {"left": 10, "top": 10, "right": 10, "bottom": 10})

    def test_equal_preference_licenses_have_a_deterministic_principal(self):
        self.seed()
        # Same geometry and window width as bulletin-1 -> equal preference tuple.
        twin = self.covering_license(
            "license-twin", {"left": 100, "top": 50, "width": 180, "height": 150}, [20, 30])
        self.publish_rows("twin-edition", [twin])
        first = self.find()
        for _ in range(3):
            self.assertEqual(self.find()["decision"], first["decision"])
        self.assertEqual(first["decision"]["license_box"]["left"], 100)

    def test_background_filing_does_not_move_principal_or_rotate_proof(self):
        self.seed()
        before = self.find()
        self.open_file()
        self.call("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1})
        # Twenty filing records: headings/quotations carry no query words and the
        # small boxes never cover the requested placement, so the license scope
        # that governs the decision is unchanged.
        archives = [license_row(f"archive-{offset:02d}", {"left": 0, "top": 0, "width": 20, "height": 20},
                                [25, 35]) for offset in range(20)]
        self.publish_rows("archive-edition", archives)
        after = self.find()
        self.assertEqual(after["decision"], before["decision"])
        self.assertEqual(after["proof"], before["proof"])
        # Only the edition label on citations moves; the content reference is stable.
        self.assertEqual([c["reference"] for c in after["citations"]],
                         [c["reference"] for c in before["citations"]])
        issued = self.call("issue-evidence-copy", self.sample["handoff"])
        self.assertEqual(issued["status"], "issued")
        self.assertEqual(issued["disposition"]["outcome"], "original_certificate_retained")
        self.assertFalse(issued["disposition"]["renewal_required"])
        self.assertIn("trade_off", issued["disposition"])

    def test_late_wider_license_keeps_tighter_principal_and_remains_issuable(self):
        self.seed()
        before = self.find()
        wider = self.covering_license(
            "late-wide", {"left": 90, "top": 40, "width": 200, "height": 170}, [20, 45])
        self.publish_rows("late-edition", [wider])
        after = self.find()
        self.assertEqual(after["decision"]["license_box"], before["decision"]["license_box"])
        self.assertTrue(after["decision"]["issuable"])

    def test_rule_change_rotates_proof_and_invalidates_prepared_dossier(self):
        self.seed()
        original = self.find()
        self.open_file()
        self.call("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1})
        self.action("stage", self.sample["revised"])
        # A staged draft must not disturb the live proof yet.
        self.assertEqual(self.find()["proof"], original["proof"])
        self.publish(self.sample["revised"])
        changed = self.find()
        self.assertNotEqual(changed["proof"], original["proof"])
        self.assertEqual(changed["decision"]["state"], "placement_withdrawn")
        self.expect_error("issue-evidence-copy", self.sample["handoff"], 410, "copy_stale")

    def test_retried_issue_returns_one_receipt(self):
        self.seed()
        self.open_file()
        self.call("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1})
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(
                lambda _: self.app.dispatch("issue-evidence-copy", self.sample["handoff"], "issue-batch"),
                range(12)))
        receipts = {body["receipt"] for body, _ in outcomes}
        applied = sum(not replayed for _, replayed in outcomes)
        self.assertEqual(len(receipts), 1)
        self.assertEqual(applied, 1)

    def test_ninety_document_search_returns_inside_two_seconds(self):
        self.seed()
        rows = [license_row(f"bulk-{offset:03d}", {"left": 0, "top": 0, "width": 20, "height": 20},
                            [25, 35], heading=f"馆藏登记{offset:03d}",
                            quotation=f"归卷备注流水{offset:03d}。") for offset in range(90)]
        for start in range(0, len(rows), 48):
            self.publish_rows(f"bulk-edition-{start}", rows[start:start + 48])
        self.find()  # warm connection
        elapsed = []
        for _ in range(10):
            mark = time.perf_counter()
            answer = self.find()
            elapsed.append(time.perf_counter() - mark)
        self.assertTrue(answer["decision"]["issuable"])
        self.assertLess(max(elapsed), 2.0)


class DispositionTests(unittest.TestCase):
    def _answer(self, issuable, proof):
        return {"proof": proof, "decision": {"state": "x", "issuable": issuable}}

    def test_retains_original_when_decision_proof_is_unchanged(self):
        saved = {"proof": "p1"}
        result = desk.disposition(saved, self._answer(True, "p1"))
        self.assertEqual(result["outcome"], "original_certificate_retained")
        self.assertFalse(result["renewal_required"])

    def test_renews_when_issuable_but_proof_rotated(self):
        result = desk.disposition({"proof": "p1"}, self._answer(True, "p2"))
        self.assertEqual(result["outcome"], "certificate_renewed")
        self.assertTrue(result["renewal_required"])

    def test_blocks_renewal_when_no_longer_issuable(self):
        result = desk.disposition({"proof": "p1"}, self._answer(False, "p2"))
        self.assertEqual(result["outcome"], "certificate_unavailable")
        self.assertTrue(result["renewal_required"])

    def test_each_outcome_states_the_other_path_as_a_cost(self):
        for issuable, proof in ((True, "p1"), (True, "p2"), (False, "p2")):
            with self.subTest(proof=proof, issuable=issuable):
                self.assertTrue(desk.disposition({"proof": "p1"}, self._answer(issuable, proof))["trade_off"])


if __name__ == "__main__":
    unittest.main()
