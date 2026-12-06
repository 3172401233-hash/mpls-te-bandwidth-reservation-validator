import unittest

from mpls_te import (
    FindingKind,
    RerouteBegin,
    RerouteEnd,
    RsvpReserve,
    RsvpRelease,
    Setup,
    SimulationEngine,
    Teardown,
)


CAPACITY = {
    "A-B": 100.0,
    "B-C": 100.0,
    "C-D": 100.0,
    "A-X": 100.0,
    "X-D": 100.0,
}
OLD_PATH = ("A-B", "B-C", "C-D")
NEW_PATH = ("A-X", "X-D")


def kinds(report):
    return {finding.kind for finding in report.findings}


class RerouteTests(unittest.TestCase):
    def test_make_before_break_keeps_double_sided_reservation(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 40.0, setup_priority=4, hold_priority=4)),
                (2, RerouteBegin("lsp1", NEW_PATH)),
                (3, RerouteEnd("lsp1")),
            ]
        )

        during = reports[1]
        for link in OLD_PATH + NEW_PATH:
            self.assertEqual(during.links[link].actual_reserved, 40.0)
            self.assertEqual(during.links[link].legal_reserved, 40.0)
        self.assertEqual(kinds(during), set())

        done = reports[2]
        self.assertEqual(len(engine.ledger.reservations), 1)
        for link in OLD_PATH:
            self.assertEqual(done.links[link].actual_reserved, 0.0)
        for link in NEW_PATH:
            self.assertEqual(done.links[link].actual_reserved, 40.0)
        self.assertNotIn(FindingKind.STALE_RESIDUAL, kinds(done))

    def test_shared_link_double_booking_counts_once_in_legal_book(self):
        capacity = {
            "A-B": 100.0,
            "B-C": 100.0,
            "C-D": 100.0,
            "B-X": 100.0,
            "X-C": 100.0,
        }
        new_path = ("A-B", "B-X", "X-C", "C-D")
        engine = SimulationEngine(capacity)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 60.0, setup_priority=4, hold_priority=4)),
                (2, RerouteBegin("lsp1", new_path)),
            ]
        )
        mbb = reports[1]
        # SE style: shared links merge to one reservation in the legal book...
        self.assertEqual(mbb.links["A-B"].legal_reserved, 60.0)
        self.assertEqual(mbb.links["C-D"].legal_reserved, 60.0)
        # ...while the raw RSVP book genuinely carries two simultaneous flows.
        self.assertEqual(mbb.links["A-B"].actual_reserved, 120.0)
        self.assertIn(FindingKind.DOUBLE_BOOKING, kinds(mbb))
        self.assertTrue(mbb.links["A-B"].over_reserved)
        # moved-only links appear only on one side
        self.assertEqual(mbb.links["B-C"].actual_reserved, 60.0)
        self.assertEqual(mbb.links["B-X"].actual_reserved, 60.0)

    def test_old_path_residual_after_switch_is_flagged(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 40.0, setup_priority=4, hold_priority=4)),
                (2, RerouteBegin("lsp1", NEW_PATH)),
                (3, RerouteEnd("lsp1", release_old=False)),
            ]
        )
        report = reports[2]
        self.assertIn(FindingKind.STALE_RESIDUAL, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 40.0)
        self.assertEqual(report.links["A-B"].legal_reserved, 0.0)
        self.assertEqual(report.links["A-X"].actual_reserved, 40.0)
        self.assertTrue(report.links["A-B"].over_reserved)
        self.assertEqual(len(engine.ledger.reservations), 2)

    def test_failed_reroute_releases_new_path_and_restores_capacity(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 40.0, setup_priority=4, hold_priority=4)),
                (2, RerouteBegin("lsp1", NEW_PATH)),
                (3, RerouteEnd("lsp1", success=False)),
            ]
        )
        report = reports[2]
        for link in NEW_PATH:
            self.assertEqual(report.links[link].actual_reserved, 0.0)
            self.assertEqual(report.links[link].available, 100.0)
        for link in OLD_PATH:
            self.assertEqual(report.links[link].actual_reserved, 40.0)
        self.assertEqual(len(engine.ledger.reservations), 1)
        self.assertEqual(engine.ledger.lsps["lsp1"].path, OLD_PATH)
        self.assertEqual(kinds(report), set())

    def test_explicit_duplicate_rsvp_reserve_is_double_booking(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 40.0, setup_priority=4, hold_priority=4)),
                (
                    2,
                    RsvpReserve(
                        "lsp1",
                        "lsp1-ghost",
                        OLD_PATH,
                        25.0,
                    ),
                ),
            ]
        )
        report = reports[1]
        self.assertIn(FindingKind.DOUBLE_BOOKING, kinds(report))
        self.assertIn(FindingKind.OVER_RESERVATION, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 65.0)

    def test_teardown_without_release_leaves_stale_residual(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", OLD_PATH, 40.0, setup_priority=4, hold_priority=4)),
                (2, Teardown("lsp1", release_reservations=False)),
            ]
        )
        report = reports[1]
        self.assertIn(FindingKind.STALE_RESIDUAL, kinds(report))
        self.assertEqual(report.links["A-B"].legal_reserved, 0.0)
        self.assertEqual(report.links["A-B"].actual_reserved, 40.0)


if __name__ == "__main__":
    unittest.main()
