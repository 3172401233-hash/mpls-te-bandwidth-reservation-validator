import unittest
from unittest import mock

from mpls_te import (
    FindingKind,
    LspStatus,
    Modify,
    Preempt,
    RerouteBegin,
    RerouteEnd,
    RsvpResize,
    Setup,
    SimulationEngine,
    Teardown,
)


class EndToEndTests(unittest.TestCase):
    def test_full_timeline_modify_preempt_reroute_and_rollback(self):
        capacity = {
            "A-B": 100.0,
            "B-C": 100.0,
            "C-D": 100.0,
            "A-X": 100.0,
            "X-D": 100.0,
        }
        old_path = ("A-B", "B-C", "C-D")
        new_path = ("A-X", "X-D")
        engine = SimulationEngine(capacity)

        engine.run(
            [
                (1, Setup("gold", old_path, 50.0, setup_priority=1, hold_priority=1)),
                (1, Setup("silver", old_path, 40.0, setup_priority=4, hold_priority=4)),
                # bandwidth change where RSVP keeps the old value
                (2, Modify("silver", new_bandwidth=70.0, rsvp_bandwidth=40.0)),
            ]
        )
        silver_path_id = engine.ledger.lsps["silver"].path_id
        reports = engine.run(
            [
                # RSVP eventually catches up
                (3, RsvpResize("silver", silver_path_id, 70.0)),
                # gold grows and must preempt silver
                (4, Modify("gold", new_bandwidth=80.0, rsvp_bandwidth=80.0)),
                (5, Preempt("gold", ["silver"])),
                # gold moves path; rollback restores full capacity on new path
                (6, RerouteBegin("gold", new_path)),
                (7, RerouteEnd("gold", success=False)),
                (8, Teardown("gold")),
            ]
        )

        self.assertIn(
            FindingKind.MISSING_RESERVATION,
            {f.kind for f in engine.reports[1].findings},
        )
        self.assertEqual(engine.reports[2].links["A-B"].actual_reserved, 120.0)
        self.assertIn(
            FindingKind.OVER_CAPACITY,
            {f.kind for f in engine.reports[2].findings},
        )

        preemption = engine.reports[4].preemptions[0]
        self.assertTrue(preemption.legal)
        self.assertTrue(preemption.necessary)
        self.assertEqual(
            engine.ledger.lsps["silver"].status, LspStatus.PREEMPTED
        )
        self.assertEqual(
            [entry.lsp_id for entry in engine.reports[4].recovery_plan],
            ["silver"],
        )
        self.assertEqual(engine.reports[4].links["A-B"].actual_reserved, 80.0)

        rolled_back = engine.reports[6]
        self.assertEqual(rolled_back.links["A-X"].actual_reserved, 0.0)
        self.assertEqual(rolled_back.links["A-X"].available, 100.0)
        self.assertEqual(rolled_back.links["A-B"].actual_reserved, 80.0)

        final = engine.reports[7]
        self.assertEqual(final.links["A-B"].actual_reserved, 0.0)
        self.assertEqual(final.links["A-B"].available, 100.0)

    def test_simulation_never_opens_sockets(self):
        engine = SimulationEngine({"A-B": 100.0})
        with mock.patch("socket.socket") as socket_cls:
            engine.run(
                [
                    (1, Setup("lsp1", ("A-B",), 40.0, setup_priority=4, hold_priority=4)),
                    (2, Modify("lsp1", new_bandwidth=60.0, rsvp_bandwidth=60.0)),
                    (3, Teardown("lsp1")),
                ]
            )
        socket_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
