"""Time-slice driven simulation engine.

The engine consumes ``(tick, event)`` pairs, applies every event belonging to
the same time slice in order, then asks the ledger to reconcile that slice.
It only computes bookkeeping results and never sends RSVP messages.
"""

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List

from .ledger import BandwidthLedger
from .model import SliceReport


@dataclass
class TimedEvent:
    tick: int
    event: Any


class SimulationEngine:
    def __init__(self, capacity: Dict[str, float]):
        self.ledger = BandwidthLedger(capacity)
        self.reports: List[SliceReport] = []

    def run(self, events: Iterable[Any]) -> List[SliceReport]:
        grouped: Dict[int, List[Any]] = defaultdict(list)
        for item in events:
            if isinstance(item, TimedEvent):
                grouped[item.tick].append(item.event)
            else:
                tick, event = item
                grouped[int(tick)].append(event)

        for tick in sorted(grouped):
            for event in grouped[tick]:
                self.ledger.apply(event)
            self.reports.append(self.ledger.tick(tick))
        return self.reports

    @property
    def latest(self) -> SliceReport:
        if not self.reports:
            raise RuntimeError("simulation has not produced any slice yet")
        return self.reports[-1]


def simulate(
    capacity: Dict[str, float], events: Iterable[Any]
) -> List[SliceReport]:
    """Convenience helper: build an engine, run all events, return reports."""

    return SimulationEngine(capacity).run(events)
