"""MPLS-TE bandwidth ledger domain model.

All objects are plain offline data structures: nothing in this module opens a
socket or emits an RSVP message.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple


EPS = 1e-9


class LspStatus(str, Enum):
    PENDING = "pending"
    UP = "up"
    MBB = "mbb"                      # make-before-break: old + new path coexist
    PREEMPTED = "preempted"
    TORN_DOWN = "torn_down"


class FindingKind(str, Enum):
    OVER_CAPACITY = "over_capacity"              # RSVP reserved > physical capacity
    OVER_RESERVATION = "over_reservation"        # RSVP reserved > intended legal book
    DOUBLE_BOOKING = "double_booking"            # duplicate reservation on one link/LSP
    STALE_BANDWIDTH = "stale_bandwidth"          # RSVP still carries the old bandwidth
    STALE_RESIDUAL = "stale_residual"            # old-path reservation was never released
    MISSING_RESERVATION = "missing_reservation"  # LSP active but no/short RSVP reservation
    WRONG_PREEMPTION = "wrong_preemption"        # illegal or unnecessary preemption
    RESIDUAL_AFTER_PREEMPT = "residual_after_preempt"


# ---------------------------------------------------------------------------
# Input events
# ---------------------------------------------------------------------------


@dataclass
class Setup:
    """Bring an LSP up and install its RSVP reservation."""

    lsp_id: str
    path: Tuple[str, ...]
    bandwidth: float
    setup_priority: int
    hold_priority: int
    rsvp_bandwidth: Optional[float] = None


@dataclass
class Modify:
    """Change the configured bandwidth of an established LSP.

    ``rsvp_bandwidth`` simulates what RSVP actually carries; when it differs
    from ``new_bandwidth`` the ledger flags a stale bandwidth reservation.
    ``rollback=True`` models a rejected change: the configuration and the
    reservation both stay at their previous values.
    """

    lsp_id: str
    new_bandwidth: float
    rsvp_bandwidth: Optional[float] = None
    rollback: bool = False


@dataclass
class RerouteBegin:
    """Start make-before-break: reserve the new path while the old one lives."""

    lsp_id: str
    new_path: Tuple[str, ...]
    rsvp_bandwidth: Optional[float] = None


@dataclass
class RerouteEnd:
    """Commit or roll back a reroute.

    ``success=False`` releases the new path and keeps the old one.
    ``release_old=False`` simulates a router that commits the new path but
    forgets to release the old RSVP reservation.
    """

    lsp_id: str
    success: bool = True
    release_old: bool = True


@dataclass
class Preempt:
    """High-priority LSP ``lsp_id`` tears down one or more ``victims``.

    ``release_reservations=False`` simulates residual RSVP state left behind
    after the preemption.
    """

    lsp_id: str
    victims: List[str]
    release_reservations: bool = True


@dataclass
class Teardown:
    lsp_id: str
    release_reservations: bool = True


@dataclass
class RsvpReserve:
    """Observed RSVP reservation event (fault injection / duplicate reserve)."""

    lsp_id: str
    path_id: str
    links: Tuple[str, ...]
    bandwidth: float


@dataclass
class RsvpRelease:
    """Observed RSVP release event."""

    lsp_id: str
    path_id: str


@dataclass
class RsvpResize:
    """Observed RSVP reservation resize event."""

    lsp_id: str
    path_id: str
    bandwidth: float


# ---------------------------------------------------------------------------
# Ledger state and reports
# ---------------------------------------------------------------------------


@dataclass
class Reservation:
    """One RSVP reservation (a flow on a specific path instance)."""

    lsp_id: str
    path_id: str
    links: Tuple[str, ...]
    bandwidth: float


@dataclass
class LspState:
    lsp_id: str
    status: LspStatus
    setup_priority: int
    hold_priority: int
    bandwidth: float
    path: Tuple[str, ...]
    path_id: Optional[str]
    new_path: Optional[Tuple[str, ...]] = None
    new_path_id: Optional[str] = None
    prev_path: Optional[Tuple[str, ...]] = None
    prev_bandwidth: float = 0.0


@dataclass
class Finding:
    kind: FindingKind
    detail: str
    link: Optional[str] = None
    lsp_id: Optional[str] = None
    excess: float = 0.0


@dataclass
class LinkReport:
    link: str
    capacity: float
    actual_reserved: float
    legal_reserved: float
    available: float
    over_reserved: bool
    over_amount: float
    findings: List[Finding] = field(default_factory=list)


@dataclass
class VictimVerdict:
    lsp_id: str
    legal: bool
    reason: str


@dataclass
class PreemptionReport:
    tick: int
    lsp_id: str
    needed: float
    necessary: bool
    legal: bool
    residual_left: bool
    victim_verdicts: List[VictimVerdict]
    findings: List[Finding] = field(default_factory=list)


@dataclass
class RecoveryEntry:
    lsp_id: str
    path: Tuple[str, ...]
    bandwidth: float
    setup_priority: int
    reason: str


@dataclass
class SliceReport:
    tick: int
    links: Dict[str, LinkReport]
    findings: List[Finding]
    preemptions: List[PreemptionReport]
    recovery_plan: List[RecoveryEntry]
