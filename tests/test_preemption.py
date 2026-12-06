import unittest

from mpls_te import (
    FindingKind,
    LspStatus,
    Preempt,
    SimulationEngine,
    Setup,
    simulate,
)


CAPACITY = {"A-B": 100.0, "B-C": 100.0, "C-D": 100.0}
PATH = ("A-B", "B-C", "C-D")


def kind_set(report):
    return {finding.kind for finding in report.findings}


class PreemptionTests(unittest.TestCase):
    def test_high_priority_lsp_preempts_and_frees_capacity(self):
        engine = SimulationEngine(CAPACITY)
        reports = engine.run(
            [
                (1, Setup("low-1", PATH, 60.0, setup_priority=5, hold_priority=5)),
                (2, Setup("low-2", PATH, 60.0, setup_priority=6, hold_priority=6)),
                (
                    3,
                    Setup(
                        "hi",
                        PATH,
                        30.0,
                        setup_priority=1,
                        hold_priority=1,
                        rsvp_bandwidth=30.0,
                    ),
                ),
                (4, Preempt("hi", ["low-1"])),
            ]
        )

        congestion = reports[1].links["A-B"]
        self.assertIn(FindingKind.OVER_CAPACITY, kind_set(reports[1]))
        self.assertLess(congestion.available, 0)

        report = reports[3]
        preemption = report.preemptions[0]
        self.assertTrue(preemption.legal)
        self.assertTrue(preemption.necessary)
        self.assertFalse(preemption.residual_left)
        self.assertEqual(
            engine.ledger.lsps["low-1"].status, LspStatus.PREEMPTED
        )
        self.assertEqual(report.links["A-B"].actual_reserved, 90.0)
        self.assertEqual(report.links["A-B"].available, 10.0)
        self.assertEqual(
            [entry.lsp_id for entry in report.recovery_plan], ["low-1"]
        )

    def test_lower_priority_cannot_preempt(self):
        reports = simulate(
            CAPACITY,
            [
                (1, Setup("holder", PATH, 80.0, setup_priority=1, hold_priority=1)),
                (2, Setup("weak", PATH, 20.0, setup_priority=7, hold_priority=7)),
                (3, Preempt("weak", ["holder"])),
            ],
        )
        preemption = reports[2].preemptions[0]
        self.assertFalse(preemption.legal)
        self.assertTrue(preemption.necessary)
        self.assertFalse(preemption.victim_verdicts[0].legal)
        self.assertIn(FindingKind.WRONG_PREEMPTION, kind_set(reports[2]))

    def test_unnecessary_preemption_is_flagged(self):
        reports = simulate(
            CAPACITY,
            [
                (1, Setup("holder", PATH, 30.0, setup_priority=5, hold_priority=5)),
                (2, Setup("hi", PATH, 20.0, setup_priority=1, hold_priority=1)),
                (3, Preempt("hi", ["holder"])),
            ],
        )
        preemption = reports[2].preemptions[0]
        self.assertFalse(preemption.legal)
        self.assertFalse(preemption.necessary)

    def test_residual_reservation_after_preemption_is_detected(self):
        reports = simulate(
            CAPACITY,
            [
                (1, Setup("low-1", PATH, 90.0, setup_priority=5, hold_priority=5)),
                (1, Setup("hi", PATH, 20.0, setup_priority=1, hold_priority=1)),
                (
                    2,
                    Preempt("hi", ["low-1"], release_reservations=False),
                ),
            ],
        )
        report = reports[1]
        preemption = report.preemptions[0]
        self.assertTrue(preemption.residual_left)
        self.assertIn(FindingKind.RESIDUAL_AFTER_PREEMPT, kind_set(report))
        self.assertEqual(report.links["A-B"].actual_reserved, 110.0)
        self.assertIn(FindingKind.OVER_CAPACITY, kind_set(report))

    def test_recovery_order_is_priority_then_bandwidth(self):
        reports = simulate(
            CAPACITY,
            [
                (1, Setup("victim-a", PATH, 40.0, setup_priority=3, hold_priority=3)),
                (1, Setup("victim-b", PATH, 50.0, setup_priority=2, hold_priority=2)),
                (1, Setup("victim-c", PATH, 50.0, setup_priority=2, hold_priority=2)),
                (2, Setup("hi", PATH, 100.0, setup_priority=0, hold_priority=0)),
                (
                    2,
                    Preempt(
                        "hi",
                        ["victim-a", "victim-b", "victim-c"],
                        release_reservations=False,
                    ),
                ),
            ],
        )
        # priority 2 before 3; equal priority -> larger id tie breaks
        order = [entry.lsp_id for entry in reports[1].recovery_plan]
        self.assertEqual(order[:2], ["victim-b", "victim-c"])
        self.assertEqual(order[2], "victim-a")


if __name__ == "__main__":
    unittest.main()
