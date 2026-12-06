"""Preemption validation and recovery ordering.

Rules implemented (offline model of RSVP-TE preemption):

* an LSP may preempt another only when its setup priority (lower number is
  stronger) beats the victim's hold priority;
* preemption must be necessary: without reclaiming the victims' bandwidth the
  preempting LSP cannot fit on every link of its path;
* after a successful preemption the victims' RSVP reservations must be gone,
  otherwise a residual reservation is reported;
* recovery restores preempted LSPs in setup-priority order, strongest first,
  breaking ties by larger bandwidth.
"""

from typing import List

from .model import (
    EPS,
    Finding,
    FindingKind,
    LspState,
    LspStatus,
    Preempt,
    PreemptionReport,
    RecoveryEntry,
    VictimVerdict,
)


class PreemptionValidator:
    def __init__(self, ledger):
        self.ledger = ledger

    def handle_preempt(self, event: Preempt) -> PreemptionReport:
        ledger = self.ledger
        findings: List[Finding] = []
        verdicts: List[VictimVerdict] = []

        preemptor = ledger.lsps.get(event.lsp_id)
        if preemptor is None or preemptor.status not in (
            LspStatus.UP,
            LspStatus.MBB,
        ):
            raise ValueError("preemptor %r is not an active LSP" % event.lsp_id)
        if not event.victims:
            raise ValueError("preemption requires at least one victim")

        victims: List[LspState] = []
        all_legal = True
        for victim_id in event.victims:
            victim = ledger.lsps.get(victim_id)
            if victim is None or victim.status not in (
                LspStatus.UP,
                LspStatus.MBB,
            ):
                all_legal = False
                findings.append(
                    Finding(
                        FindingKind.WRONG_PREEMPTION,
                        "lsp %r is not an active LSP and cannot be preempted"
                        % victim_id,
                        lsp_id=victim_id,
                    )
                )
                verdicts.append(
                    VictimVerdict(
                        victim_id, False, "victim is not an active LSP"
                    )
                )
                continue
            if preemptor.setup_priority >= victim.hold_priority:
                all_legal = False
                findings.append(
                    Finding(
                        FindingKind.WRONG_PREEMPTION,
                        "lsp %r setup priority %d cannot preempt %r hold priority %d"
                        % (
                            preemptor.lsp_id,
                            preemptor.setup_priority,
                            victim_id,
                            victim.hold_priority,
                        ),
                        lsp_id=victim_id,
                    )
                )
                verdicts.append(
                    VictimVerdict(
                        victim_id,
                        False,
                        "setup priority %d does not beat hold priority %d"
                        % (preemptor.setup_priority, victim.hold_priority),
                    )
                )
                continue
            victims.append(victim)
            verdicts.append(VictimVerdict(victim_id, True, "priority allows preemption"))

        necessary = self._is_necessary(preemptor, victims)
        if not necessary:
            all_legal = False
            findings.append(
                Finding(
                    FindingKind.WRONG_PREEMPTION,
                    "lsp %r has enough free capacity; preemption is unnecessary"
                    % preemptor.lsp_id,
                    lsp_id=preemptor.lsp_id,
                )
            )

        reclaimable = self._reclaimable_by_link(victims)

        for victim in victims:
            victim.status = LspStatus.PREEMPTED
            if event.release_reservations:
                for reservation in ledger._reservations_of(victim.lsp_id):
                    ledger.reservations.remove(reservation)

        residual_left = False
        if event.release_reservations:
            for victim in victims:
                leftovers = ledger._reservations_of(victim.lsp_id)
                if leftovers:
                    residual_left = True
                    for reservation in leftovers:
                        findings.append(
                            Finding(
                                FindingKind.RESIDUAL_AFTER_PREEMPT,
                                "lsp %r was preempted but path %s still reserves %.3f"
                                % (
                                    victim.lsp_id,
                                    reservation.path_id,
                                    reservation.bandwidth,
                                ),
                                lsp_id=victim.lsp_id,
                                excess=reservation.bandwidth,
                            )
                        )
        else:
            residual_left = True
            findings.append(
                Finding(
                    FindingKind.RESIDUAL_AFTER_PREEMPT,
                    "preemption of %s kept their RSVP reservations"
                    % ",".join(v.lsp_id for v in victims),
                    excess=sum(
                        r.bandwidth
                        for v in victims
                        for r in ledger._reservations_of(v.lsp_id)
                    ),
                )
            )

        return PreemptionReport(
            tick=-1,
            lsp_id=preemptor.lsp_id,
            needed=preemptor.bandwidth,
            necessary=necessary,
            legal=all_legal and necessary,
            residual_left=residual_left,
            victim_verdicts=verdicts,
            findings=findings,
        )

    def _is_necessary(
        self, preemptor: LspState, victims: List[LspState]
    ) -> bool:
        ledger = self.ledger
        for link in preemptor.path:
            free = ledger.capacity[link] - ledger.actual_on(link)
            reclaim = self._reclaimable_by_link(victims).get(link, 0.0)
            if free + reclaim + EPS < preemptor.bandwidth:
                return True
        return False

    @staticmethod
    def _reclaimable_by_link(victims: List[LspState]) -> dict:
        reclaimable: dict = {}
        for victim in victims:
            for link in victim.path:
                reclaimable[link] = (
                    reclaimable.get(link, 0.0) + victim.bandwidth
                )
        return reclaimable


def build_recovery_plan(ledger) -> List[RecoveryEntry]:
    preempted = [
        lsp
        for lsp in ledger.lsps.values()
        if lsp.status == LspStatus.PREEMPTED
    ]
    preempted.sort(
        key=lambda lsp: (lsp.setup_priority, -lsp.bandwidth, lsp.lsp_id)
    )
    return [
        RecoveryEntry(
            lsp_id=lsp.lsp_id,
            path=lsp.path,
            bandwidth=lsp.bandwidth,
            setup_priority=lsp.setup_priority,
            reason=(
                "reestablish after preemption; priority %d" % lsp.setup_priority
            ),
        )
        for lsp in preempted
    ]
