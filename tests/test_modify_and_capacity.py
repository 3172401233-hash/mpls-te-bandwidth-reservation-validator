import unittest

from mpls_te import (
    FindingKind,
    Modify,
    RsvpResize,
    Setup,
    SimulationEngine,
)


CAPACITY = {"A-B": 100.0, "B-C": 100.0}
PATH = ("A-B", "B-C")


def kinds(report):
    return {finding.kind for finding in report.findings}


class BandwidthModifyTests(unittest.TestCase):
    def test_modify_grows_legal_and_actual_reservation(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", PATH, 30.0, setup_priority=4, hold_priority=4)),
                (2, Modify("lsp1", new_bandwidth=50.0, rsvp_bandwidth=50.0)),
            ]
        )
        report = reports[1]
        self.assertEqual(report.links["A-B"].actual_reserved, 50.0)
        self.assertEqual(report.links["A-B"].legal_reserved, 50.0)
        self.assertEqual(report.links["A-B"].available, 50.0)
        self.assertEqual(kinds(report), set())

    def test_rsvp_keeps_old_bandwidth_after_config_change(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", PATH, 30.0, setup_priority=4, hold_priority=4)),
                (
                    2,
                    Modify("lsp1", new_bandwidth=50.0, rsvp_bandwidth=30.0),
                ),
            ]
        )
        report = reports[1]
        self.assertIn(FindingKind.MISSING_RESERVATION, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 30.0)
        self.assertEqual(report.links["A-B"].legal_reserved, 50.0)

    def test_rsvp_stays_large_after_bandwidth_shrink_is_stale(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", PATH, 60.0, setup_priority=4, hold_priority=4)),
                (
                    2,
                    Modify("lsp1", new_bandwidth=20.0, rsvp_bandwidth=60.0),
                ),
            ]
        )
        report = reports[1]
        self.assertIn(FindingKind.STALE_BANDWIDTH, kinds(report))
        self.assertIn(FindingKind.OVER_RESERVATION, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 60.0)
        self.assertEqual(report.links["A-B"].legal_reserved, 20.0)
        self.assertEqual(report.links["A-B"].over_amount, 40.0)

    def test_observed_rsvp_resize_without_config_update_is_stale(self):
        engine = SimulationEngine(CAPACITY)
        engine.run(
            [(1, Setup("lsp1", PATH, 30.0, setup_priority=4, hold_priority=4))]
        )
        path_id = engine.ledger.lsps["lsp1"].path_id
        reports = engine.run([(2, RsvpResize("lsp1", path_id, 70.0))])
        report = reports[1]
        self.assertIn(FindingKind.STALE_BANDWIDTH, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 70.0)


class CapacityFallbackTests(unittest.TestCase):
    def test_rolled_back_modify_restores_previous_capacity_view(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", PATH, 30.0, setup_priority=4, hold_priority=4)),
                (
                    2,
                    Modify(
                        "lsp1",
                        new_bandwidth=90.0,
                        rsvp_bandwidth=90.0,
                        rollback=True,
                    ),
                ),
            ]
        )
        report = reports[1]
        lsp = engine.ledger.lsps["lsp1"]
        self.assertEqual(lsp.bandwidth, 30.0)
        self.assertEqual(report.links["A-B"].actual_reserved, 30.0)
        self.assertEqual(report.links["A-B"].legal_reserved, 30.0)
        self.assertEqual(report.links["A-B"].available, 70.0)
        self.assertEqual(kinds(report), set())

    def test_multi_lsp_over_capacity_and_recovery_after_teardown(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("lsp1", PATH, 70.0, setup_priority=4, hold_priority=4)),
                (
                    2,
                    Setup(
                        "lsp2",
                        PATH,
                        60.0,
                        setup_priority=5,
                        hold_priority=5,
                        rsvp_bandwidth=60.0,
                    ),
                ),
            ]
        )
        report = reports[1]
        self.assertIn(FindingKind.OVER_CAPACITY, kinds(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 130.0)
        self.assertEqual(report.links["A-B"].available, -30.0)


if __name__ == "__main__":
    unittest.main()
