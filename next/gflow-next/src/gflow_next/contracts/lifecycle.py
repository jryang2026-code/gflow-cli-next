"""Submit lifecycle shared by every adapter (upstream, Ego, CU, verified shapes).

    prepared -> sending -> accepted -> completed
                       \\-> unknown -> (reconcile) -> accepted | not_sent
    prepared -> cancelled ; sending is never cancelled (reconcile owns it)

Only a record that is provably `not_sent` (or `failed_safe` in a UiResult) may be
re-scheduled. Anything that reached `sending` must be reconciled first.
"""

from __future__ import annotations

from enum import StrEnum


class SubmitPhase(StrEnum):
    NOT_SENT = "not_sent"  # prepared; nothing left the machine
    SENDING = "sending"  # checkpoint written right before the click/request
    ACCEPTED = "accepted"  # provider acknowledged (media/workflow id known)
    UNKNOWN = "unknown"  # process died or timed out after `sending`
    COMPLETED = "completed"  # artifact fetched and verified
    CANCELLED = "cancelled"  # withdrawn while still not_sent


_ALLOWED: dict[SubmitPhase, frozenset[SubmitPhase]] = {
    SubmitPhase.NOT_SENT: frozenset({SubmitPhase.SENDING, SubmitPhase.CANCELLED}),
    SubmitPhase.SENDING: frozenset({SubmitPhase.ACCEPTED, SubmitPhase.UNKNOWN}),
    SubmitPhase.UNKNOWN: frozenset({SubmitPhase.ACCEPTED, SubmitPhase.NOT_SENT}),
    SubmitPhase.ACCEPTED: frozenset({SubmitPhase.COMPLETED, SubmitPhase.UNKNOWN}),
    SubmitPhase.COMPLETED: frozenset(),
    SubmitPhase.CANCELLED: frozenset(),
}


class IllegalTransition(ValueError):
    pass


def can_transition(src: SubmitPhase | str, dst: SubmitPhase | str) -> bool:
    return SubmitPhase(dst) in _ALLOWED[SubmitPhase(src)]


def check_transition(src: SubmitPhase | str, dst: SubmitPhase | str) -> SubmitPhase:
    if not can_transition(src, dst):
        raise IllegalTransition(f"submit phase {src!s} -> {dst!s} is not allowed")
    return SubmitPhase(dst)


def may_reschedule(phase: SubmitPhase | str) -> bool:
    """True only when nothing can have been sent (safe to submit again)."""
    return SubmitPhase(phase) in {SubmitPhase.NOT_SENT, SubmitPhase.CANCELLED}
