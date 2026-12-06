"""Offline bandwidth ledger for MPLS-TE links.

The ledger keeps two books per time slice:

* the *actual* book: RSVP reservations observed on the links, including stale
  and duplicate entries;
* the *legal* (intended) book: what each active LSP configuration is entitled
  to, treating make-before-break as a shared-explicit reservation (old and new
  path on the same link count once).

Reconciling the two books surfaces over-reservation, stale bandwidth, stale
old-path residuals and missing reservations.
"""

from typing import Dict, List, Optional, Tuple

from .model import (
    EPS,
    Finding,
    FindingKind,
    LinkReport,
    LspState,
    LspStatus,
    Modify,
    Preempt,
    RerouteBegin,
    RerouteEnd,
    Reservation,
    RsvpRelease,
    RsvpReserve,
    RsvpResize,
    Setup,
    SliceReport,
    Teardown,
)


class BandwidthLedger:
    def __init__(self, capacity: Dict[str, float]):
        if not capacity:
            raise ValueError("at least one link capacity is required")
        self.capacity: Dict[str, float] = dict(capacity)
        self.lsps: Dict[str, LspState] = {}
        self.reservations: List[Reservation] = []
        self.findings: List[Finding] = []
        self.link_reports: Dict[str, LinkReport] = {}
        self.preemptions: List = []
        self._path_seq = 0

    # ------------------------------------------------------------------ utils

    def _next_path_id(self, lsp_id: str) -> str:
        self._path_seq += 1
        return "%s-p%d" % (lsp_id, self._path_seq)

    def _check_links(self, links: Tuple[str, ...]) -> None:
        for link in links:
            if link not in self.capacity:
                raise ValueError("unknown link %r" % link)

    def _find_reservation(self, lsp_id: str, path_id: str) -> Reservation:
        for reservation in self.reservations:
            if reservation.lsp_id == lsp_id and reservation.path_id == path_id:
                return reservation
        raise ValueError(
            "no reservation for lsp=%r path_id=%r" % (lsp_id, path_id)
        )

    def _reservations_of(self, lsp_id: str) -> List[Reservation]:
        return [r for r in self.reservations if r.lsp_id == lsp_id]

    def _remove_reservation(self, lsp_id: str, path_id: str) -> None:
        reservation = self._find_reservation(lsp_id, path_id)
        self.reservations.remove(reservation)

    def actual_on(self, link: str) -> float:
        return round6(
            sum(r.bandwidth for r in self.reservations if link in r.links)
        )

    def actual_contribution(self, lsp_id: str, link: str) -> float:
        return round6(
            sum(
                r.bandwidth
                for r in self._reservations_of(lsp_id)
                if link in r.links
            )
        )

    def _expected_contribution(self, lsp: LspState, link: str) -> float:
        if lsp.status not in (LspStatus.UP, LspStatus.MBB):
            return 0.0
        on_old = link in lsp.path
        on_new = bool(
            lsp.status == LspStatus.MBB
            and lsp.new_path is not None
            and link in lsp.new_path
        )
        return lsp.bandwidth if (on_old or on_new) else 0.0

    def legal_on(self, link: str) -> float:
        return round6(
            sum(
                self._expected_contribution(lsp, link)
                for lsp in self.lsps.values()
            )
        )

    def available_on(self, link: str) -> float:
        return round6(self.capacity[link] - self.actual_on(link))

    # ---------------------------------------------------------------- events

    def apply(self, event) -> None:
        handler = {
            Setup: self._apply_setup,
            Modify: self._apply_modify,
            RerouteBegin: self._apply_reroute_begin,
            RerouteEnd: self._apply_reroute_end,
            Preempt: self._apply_preempt,
            Teardown: self._apply_teardown,
            RsvpReserve: self._apply_rsvp_reserve,
            RsvpRelease: self._apply_rsvp_release,
            RsvpResize: self._apply_rsvp_resize,
        }.get(type(event))
        if handler is None:
            raise ValueError("unsupported event %r" % type(event).__name__)
        handler(event)

    def _apply_setup(self, event: Setup) -> None:
        if event.lsp_id in self.lsps:
            raise ValueError("duplicate setup for lsp %r" % event.lsp_id)
        if not (0 <= event.setup_priority <= 7 and 0 <= event.hold_priority <= 7):
            raise ValueError("RSVP priorities must be in [0, 7]")
        if event.setup_priority > event.hold_priority:
            raise ValueError("setup priority cannot be weaker than hold priority")
        if event.bandwidth < 0:
            raise ValueError("bandwidth must be non-negative")
        self._check_links(event.path)
        path_id = self._next_path_id(event.lsp_id)
        rsvp_bandwidth = (
            event.bandwidth if event.rsvp_bandwidth is None else event.rsvp_bandwidth
        )
        self.lsps[event.lsp_id] = LspState(
            lsp_id=event.lsp_id,
            status=LspStatus.UP,
            setup_priority=event.setup_priority,
            hold_priority=event.hold_priority,
            bandwidth=event.bandwidth,
            path=tuple(event.path),
            path_id=path_id,
            prev_bandwidth=event.bandwidth,
        )
        self.reservations.append(
            Reservation(event.lsp_id, path_id, tuple(event.path), rsvp_bandwidth)
        )

    def _apply_modify(self, event: Modify) -> None:
        lsp = self._require_active(event.lsp_id)
        if event.rollback:
            return
        if event.new_bandwidth < 0:
            raise ValueError("bandwidth must be non-negative")
        lsp.prev_bandwidth = lsp.bandwidth
        lsp.bandwidth = event.new_bandwidth
        if event.rsvp_bandwidth is not None:
            reservation = self._find_reservation(lsp.lsp_id, lsp.path_id)
            reservation.bandwidth = event.rsvp_bandwidth

    def _apply_reroute_begin(self, event: RerouteBegin) -> None:
        lsp = self._require_active(event.lsp_id)
        if lsp.status == LspStatus.MBB:
            raise ValueError("lsp %r is already in make-before-break" % lsp.lsp_id)
        self._check_links(event.new_path)
        new_path_id = self._next_path_id(lsp.lsp_id)
        bandwidth = (
            lsp.bandwidth if event.rsvp_bandwidth is None else event.rsvp_bandwidth
        )
        lsp.status = LspStatus.MBB
        lsp.new_path = tuple(event.new_path)
        lsp.new_path_id = new_path_id
        self.reservations.append(
            Reservation(lsp.lsp_id, new_path_id, tuple(event.new_path), bandwidth)
        )

    def _apply_reroute_end(self, event: RerouteEnd) -> None:
        lsp = self.lsps.get(event.lsp_id)
        if lsp is None or lsp.status != LspStatus.MBB:
            raise ValueError("lsp %r has no reroute in progress" % event.lsp_id)
        old_path_id, new_path_id = lsp.path_id, lsp.new_path_id
        old_path = lsp.path
        if event.success:
            if event.release_old:
                self._remove_reservation(lsp.lsp_id, old_path_id)
            lsp.prev_path = old_path
            lsp.path = lsp.new_path
            lsp.path_id = new_path_id
        else:
            self._remove_reservation(lsp.lsp_id, new_path_id)
        lsp.status = LspStatus.UP
        lsp.new_path = None
        lsp.new_path_id = None

    def _apply_preempt(self, event: Preempt) -> None:
        from .validator import PreemptionValidator

        report = PreemptionValidator(self).handle_preempt(event)
        self.preemptions.append(report)
        self.findings.extend(report.findings)

    def _apply_teardown(self, event: Teardown) -> None:
        lsp = self.lsps.get(event.lsp_id)
        if lsp is None:
            raise ValueError("unknown lsp %r" % event.lsp_id)
        lsp.status = LspStatus.TORN_DOWN
        if event.release_reservations:
            for reservation in self._reservations_of(lsp.lsp_id):
                self.reservations.remove(reservation)

    def _apply_rsvp_reserve(self, event: RsvpReserve) -> None:
        if event.lsp_id not in self.lsps:
            raise ValueError("unknown lsp %r" % event.lsp_id)
        self._check_links(event.links)
        self.reservations.append(
            Reservation(
                event.lsp_id,
                event.path_id,
                tuple(event.links),
                event.bandwidth,
            )
        )

    def _apply_rsvp_release(self, event: RsvpRelease) -> None:
        self._remove_reservation(event.lsp_id, event.path_id)

    def _apply_rsvp_resize(self, event: RsvpResize) -> None:
        reservation = self._find_reservation(event.lsp_id, event.path_id)
        reservation.bandwidth = event.bandwidth

    def _require_active(self, lsp_id: str) -> LspState:
        lsp = self.lsps.get(lsp_id)
        if lsp is None or lsp.status not in (LspStatus.UP, LspStatus.MBB):
            raise ValueError("lsp %r is not active" % lsp_id)
        return lsp

    # -------------------------------------------------------------- reconcile

    def tick(self, tick_index: int) -> SliceReport:
        tick_preemptions = list(self.preemptions)
        self.preemptions = []
        self.findings = [
            finding
            for report in tick_preemptions
            for finding in report.findings
        ]
        self.link_reports = {}
        for report in tick_preemptions:
            report.tick = tick_index

        for link, capacity in self.capacity.items():
            link_findings: List[Finding] = []
            actual = self.actual_on(link)
            legal = self.legal_on(link)
            self._reconcile_lsps(link, link_findings)

            if actual > capacity + EPS:
                link_findings.append(
                    Finding(
                        FindingKind.OVER_CAPACITY,
                        "RSVP reserved %.3f exceeds capacity %.3f"
                        % (actual, capacity),
                        link=link,
                        excess=round6(actual - capacity),
                    )
                )
            if actual > legal + EPS:
                link_findings.append(
                    Finding(
                        FindingKind.OVER_RESERVATION,
                        "actual reservation %.3f exceeds legal %.3f"
                        % (actual, legal),
                        link=link,
                        excess=round6(actual - legal),
                    )
                )

            self.findings.extend(link_findings)
            self.link_reports[link] = LinkReport(
                link=link,
                capacity=capacity,
                actual_reserved=actual,
                legal_reserved=legal,
                available=round6(capacity - actual),
                over_reserved=actual > legal + EPS,
                over_amount=round6(max(0.0, actual - legal)),
                findings=link_findings,
            )

        from .validator import build_recovery_plan

        return SliceReport(
            tick=tick_index,
            links=dict(self.link_reports),
            findings=list(self.findings),
            preemptions=tick_preemptions,
            recovery_plan=build_recovery_plan(self),
        )

    def _reconcile_lsps(self, link: str, out: List[Finding]) -> None:
        for lsp in self.lsps.values():
            actual = self.actual_contribution(lsp.lsp_id, link)
            expected = self._expected_contribution(lsp, link)
            if actual <= EPS and expected <= EPS:
                continue

            if actual > expected + EPS:
                out.append(
                    Finding(
                        self._classify_excess(lsp, link),
                        self._excess_detail(lsp, link, actual, expected),
                        link=link,
                        lsp_id=lsp.lsp_id,
                        excess=round6(actual - expected),
                    )
                )
            elif actual + EPS < expected:
                out.append(
                    Finding(
                        FindingKind.MISSING_RESERVATION,
                        "lsp %r reserves %.3f but %.3f is configured on link %r"
                        % (lsp.lsp_id, actual, expected, link),
                        link=link,
                        lsp_id=lsp.lsp_id,
                        excess=round6(expected - actual),
                    )
                )

    def _classify_excess(self, lsp: LspState, link: str) -> FindingKind:
        if lsp.status == LspStatus.MBB and link in lsp.path and link in (
            lsp.new_path or ()
        ):
            return FindingKind.DOUBLE_BOOKING
        if lsp.status in (LspStatus.PREEMPTED, LspStatus.TORN_DOWN):
            return FindingKind.STALE_RESIDUAL
        if (
            lsp.status == LspStatus.UP
            and lsp.prev_path is not None
            and link in lsp.prev_path
            and link not in lsp.path
        ):
            return FindingKind.STALE_RESIDUAL
        if len([r for r in self._reservations_of(lsp.lsp_id) if link in r.links]) > 1:
            return FindingKind.DOUBLE_BOOKING
        return FindingKind.STALE_BANDWIDTH

    @staticmethod
    def _excess_detail(
        lsp: LspState, link: str, actual: float, expected: float
    ) -> str:
        return (
            "lsp %r holds %.3f RSVP bandwidth versus %.3f intended on link %r"
            % (lsp.lsp_id, actual, expected, link)
        )


def round6(value: float) -> float:
    return round(float(value), 6)
