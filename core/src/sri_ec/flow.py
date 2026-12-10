"""Idempotent send policy for one SRI document (pure: no I/O, no clock reads).

States: ``draft -> signed -> sent(RECIBIDA) -> authorized | not_authorized |
pending(EN PROCESO / 43 / 70) | error_transient``, plus ``rejected`` (DEVUELTA).

Rules (Ficha técnica v2.34, section 11 notes):

* A document keeps its access key and sequential for life: there is no step that
  asks for a new one.
* A timeout or network error while sending is ambiguous, so the document goes to
  ``error_transient`` and must be *queried* before any resend. Only a negative query
  (nothing registered) re-opens sending, and a resend is idempotent anyway because
  the SRI answers 43 for a registered key.
* 43 (already registered) and 70 (in process) mean "query", never "resend".
* Waiting states are queried with bounded exponential backoff and give up after 24 h
  (the SRI's own maximum), asking for human review instead of resending.

The adapter persists ``state``, the number of queries made (``attempts``), when the
wait started (``since``) and when the last SRI call happened (``last_attempt_at``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Union

from .errors import Action, SriMessageInfo, classify
from .sri_client.models import (
    AuthorizationResult,
    AuthorizationState,
    ReceptionResult,
    ReceptionState,
    SriUnavailable,
)

BACKOFF_SECONDS: tuple[int, ...] = (5, 15, 60, 300, 900, 3600)
MAX_PENDING = timedelta(hours=24)

Result = Union[ReceptionResult, AuthorizationResult, SriUnavailable, None]


class FlowState(str, Enum):
    DRAFT = "draft"
    SIGNED = "signed"
    SENT = "sent"
    AUTHORIZED = "authorized"
    REJECTED = "rejected"
    NOT_AUTHORIZED = "not_authorized"
    PENDING = "pending"
    ERROR_TRANSIENT = "error_transient"


class StepKind(str, Enum):
    SIGN = "sign"
    SEND = "send"
    QUERY = "query"
    WAIT_UNTIL = "wait_until"
    NEEDS_FIX = "needs_fix"
    STOP = "stop"
    DONE = "done"


class InvalidTransition(Exception):
    """The event is not valid for the current state (would risk a double send)."""


@dataclass(frozen=True)
class Step:
    kind: StepKind
    reason: str = ""
    run_at: datetime | None = None  # WAIT_UNTIL: do ``then`` at this time
    then: StepKind | None = None
    errors: tuple[SriMessageInfo, ...] = ()


# --- message helpers ------------------------------------------------------------


def _blocking(messages) -> tuple[SriMessageInfo, ...]:
    """Catalog entries of the error messages (advisories are ignored)."""
    infos = tuple(classify(m.identifier) for m in messages if m.is_error)
    return tuple(i for i in infos if i.action is not Action.WARNING)


def _messages_of(result: Result):
    if isinstance(result, ReceptionResult):
        return result.messages
    if isinstance(result, AuthorizationResult) and result.latest is not None:
        return result.latest.messages
    return ()


# --- transitions ----------------------------------------------------------------


def mark_signed(state: FlowState) -> FlowState:
    """The document was (re)signed: valid for a new draft or after fixing it."""
    if state in (FlowState.DRAFT, FlowState.REJECTED, FlowState.NOT_AUTHORIZED):
        return FlowState.SIGNED
    raise InvalidTransition(f"cannot sign a document in state {state.value}")


def on_send_result(
    state: FlowState, outcome: ReceptionResult | SriUnavailable
) -> FlowState:
    if state is not FlowState.SIGNED:
        raise InvalidTransition(f"cannot send from state {state.value}")
    if isinstance(outcome, SriUnavailable):
        return FlowState.ERROR_TRANSIENT
    if outcome.state is ReceptionState.RECIBIDA:
        return FlowState.SENT
    actions = {i.action for i in _blocking(outcome.messages)}
    if Action.QUERY_AUTHORIZATION in actions:
        return FlowState.PENDING
    if actions == {Action.RETRY_LATER}:
        return FlowState.ERROR_TRANSIENT
    return FlowState.REJECTED


_WAITING = (FlowState.SENT, FlowState.PENDING, FlowState.ERROR_TRANSIENT)


def on_query_result(
    state: FlowState, outcome: AuthorizationResult | SriUnavailable
) -> FlowState:
    if state not in _WAITING:
        raise InvalidTransition(f"cannot query from state {state.value}")
    if isinstance(outcome, SriUnavailable):
        return state
    latest = outcome.latest
    if latest is None:
        # Nothing registered. After an ambiguous send that makes a same-key resend
        # safe; otherwise the SRI simply has not indexed the document yet.
        return FlowState.SIGNED if state is FlowState.ERROR_TRANSIENT else state
    if latest.state is AuthorizationState.AUTORIZADO:
        return FlowState.AUTHORIZED
    if latest.state is AuthorizationState.NO_AUTORIZADO:
        return FlowState.NOT_AUTHORIZED
    return FlowState.PENDING


# --- next step ------------------------------------------------------------------


def _backoff(attempts: int) -> timedelta:
    index = min(max(attempts, 0), len(BACKOFF_SECONDS) - 1)
    return timedelta(seconds=BACKOFF_SECONDS[index])


def _wait_step(
    now: datetime,
    attempts: int,
    last_attempt_at: datetime | None,
    immediate: bool,
) -> Step:
    if last_attempt_at is None or immediate:
        return Step(StepKind.QUERY, "query the authorization status")
    run_at = last_attempt_at + _backoff(attempts)
    if now >= run_at:
        return Step(StepKind.QUERY, "query the authorization status")
    return Step(
        StepKind.WAIT_UNTIL,
        "backoff before the next authorization query",
        run_at=run_at,
        then=StepKind.QUERY,
    )


def _terminal_error_step(last_result: Result) -> Step:
    errors = _blocking(_messages_of(last_result))
    if not errors:
        return Step(StepKind.STOP, "no usable SRI message: human review needed")
    stoppers = tuple(e for e in errors if e.action is Action.STOP)
    if stoppers:
        return Step(StepKind.STOP, "taxpayer or configuration problem", errors=stoppers)
    return Step(
        StepKind.NEEDS_FIX,
        "fix the document and resend with the same key",
        errors=errors,
    )


def next_action(
    state: FlowState,
    last_result: Result,
    attempts: int,
    now: datetime,
    *,
    since: datetime | None = None,
    last_attempt_at: datetime | None = None,
) -> Step:
    """Decide the next step for a document. Pure and idempotent."""
    if state is FlowState.DRAFT:
        return Step(StepKind.SIGN, "sign the document")
    if state is FlowState.SIGNED:
        return Step(StepKind.SEND, "send the signed document")
    if state is FlowState.AUTHORIZED:
        return Step(StepKind.DONE, "authorized")
    if state in (FlowState.REJECTED, FlowState.NOT_AUTHORIZED):
        return _terminal_error_step(last_result)

    # SENT / PENDING / ERROR_TRANSIENT: ask the SRI, never resend.
    if now - (since or now) > MAX_PENDING:
        return Step(
            StepKind.STOP,
            "no final answer after 24 h: check the SRI portal; "
            "do not resend or renumber",
        )
    already_registered = (
        attempts == 0
        and isinstance(last_result, ReceptionResult)
        and any(i.code == 43 for i in _blocking(last_result.messages))
    )
    return _wait_step(now, attempts, last_attempt_at, already_registered)
