from datetime import datetime, timedelta, timezone

import pytest

from sri_ec.errors import Action
from sri_ec.flow import (
    BACKOFF_SECONDS,
    MAX_PENDING,
    FlowState,
    InvalidTransition,
    StepKind,
    mark_signed,
    next_action,
    on_query_result,
    on_send_result,
)
from sri_ec.sri_client import (
    Authorization,
    AuthorizationResult,
    AuthorizationState,
    Message,
    ReceptionResult,
    ReceptionState,
    ReceptionVoucher,
    SriUnavailable,
)

KEY = "0503201201176099992000110010030009900641234567819"
T0 = datetime(2026, 10, 12, 10, 0, tzinfo=timezone(timedelta(hours=-5)))
S = FlowState


def msg(code, kind="ERROR"):
    return Message(str(code), "TEXT", None, kind)


def reception(state, *codes):
    voucher = ReceptionVoucher(KEY, tuple(msg(c) for c in codes))
    return ReceptionResult(state, (voucher,) if codes else ())


RECIBIDA = reception(ReceptionState.RECIBIDA)


def devuelta(*codes):
    return reception(ReceptionState.DEVUELTA, *codes)


def auth(state, *codes):
    a = Authorization(state, None, None, "PRUEBAS", None, tuple(msg(c) for c in codes))
    return AuthorizationResult(KEY, 1, (a,))


NOT_FOUND = AuthorizationResult(KEY, 0, ())
AUTORIZADO = auth(AuthorizationState.AUTORIZADO)
UNAVAILABLE = SriUnavailable("boom", kind="timeout")


# --- transitions --------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "outcome", "expected"),
    [
        (S.SIGNED, RECIBIDA, S.SENT),
        (S.SIGNED, devuelta(35), S.REJECTED),
        (S.SIGNED, devuelta(35, 52), S.REJECTED),
        (S.SIGNED, devuelta(2), S.REJECTED),
        (S.SIGNED, devuelta(999), S.REJECTED),
        (S.SIGNED, devuelta(), S.REJECTED),
        (S.SIGNED, devuelta(43), S.PENDING),
        (S.SIGNED, devuelta(70), S.PENDING),
        (S.SIGNED, devuelta(35, 43), S.PENDING),
        (S.SIGNED, devuelta(50), S.ERROR_TRANSIENT),
        (S.SIGNED, UNAVAILABLE, S.ERROR_TRANSIENT),
    ],
)
def test_send_transitions(state, outcome, expected):
    assert on_send_result(state, outcome) is expected


@pytest.mark.parametrize(
    ("state", "outcome", "expected"),
    [
        (S.SENT, AUTORIZADO, S.AUTHORIZED),
        (S.PENDING, AUTORIZADO, S.AUTHORIZED),
        (S.ERROR_TRANSIENT, AUTORIZADO, S.AUTHORIZED),
        (S.SENT, auth(AuthorizationState.NO_AUTORIZADO, 39), S.NOT_AUTHORIZED),
        (S.PENDING, auth(AuthorizationState.NO_AUTORIZADO, 52), S.NOT_AUTHORIZED),
        (
            S.ERROR_TRANSIENT,
            auth(AuthorizationState.NO_AUTORIZADO, 39),
            S.NOT_AUTHORIZED,
        ),
        (S.SENT, auth(AuthorizationState.EN_PROCESO), S.PENDING),
        (S.PENDING, auth(AuthorizationState.EN_PROCESO), S.PENDING),
        (S.ERROR_TRANSIENT, auth(AuthorizationState.EN_PROCESO), S.PENDING),
        # not found yet: waiting states keep waiting ...
        (S.SENT, NOT_FOUND, S.SENT),
        (S.PENDING, NOT_FOUND, S.PENDING),
        # ... but after an ambiguous send, "not found" makes a same-key resend safe.
        (S.ERROR_TRANSIENT, NOT_FOUND, S.SIGNED),
        # a failing query never changes what we know
        (S.SENT, UNAVAILABLE, S.SENT),
        (S.PENDING, UNAVAILABLE, S.PENDING),
        (S.ERROR_TRANSIENT, UNAVAILABLE, S.ERROR_TRANSIENT),
    ],
)
def test_query_transitions(state, outcome, expected):
    assert on_query_result(state, outcome) is expected


@pytest.mark.parametrize(
    "state",
    [
        S.DRAFT,
        S.SENT,
        S.AUTHORIZED,
        S.REJECTED,
        S.NOT_AUTHORIZED,
        S.PENDING,
        S.ERROR_TRANSIENT,
    ],
)
def test_send_is_only_valid_from_signed(state):
    with pytest.raises(InvalidTransition):
        on_send_result(state, RECIBIDA)


@pytest.mark.parametrize(
    "state", [S.DRAFT, S.SIGNED, S.AUTHORIZED, S.REJECTED, S.NOT_AUTHORIZED]
)
def test_query_is_not_valid_from_non_waiting_states(state):
    with pytest.raises(InvalidTransition):
        on_query_result(state, AUTORIZADO)


@pytest.mark.parametrize("state", [S.DRAFT, S.REJECTED, S.NOT_AUTHORIZED])
def test_mark_signed_after_creation_or_fix(state):
    assert mark_signed(state) is S.SIGNED


@pytest.mark.parametrize(
    "state", [S.SIGNED, S.SENT, S.AUTHORIZED, S.PENDING, S.ERROR_TRANSIENT]
)
def test_cannot_resign_a_document_that_may_exist_at_the_sri(state):
    with pytest.raises(InvalidTransition):
        mark_signed(state)


# --- next_action --------------------------------------------------------------

KIND = StepKind


@pytest.mark.parametrize(
    ("state", "last", "kind"),
    [
        (S.DRAFT, None, KIND.SIGN),
        (S.SIGNED, None, KIND.SEND),
        (S.AUTHORIZED, AUTORIZADO, KIND.DONE),
        (S.REJECTED, devuelta(35), KIND.NEEDS_FIX),
        (S.REJECTED, devuelta(36, 52), KIND.NEEDS_FIX),
        (S.REJECTED, devuelta(2), KIND.STOP),
        (S.REJECTED, devuelta(35, 2), KIND.STOP),
        (S.REJECTED, devuelta(999), KIND.STOP),
        (S.REJECTED, devuelta(), KIND.STOP),
        (S.REJECTED, devuelta(45), KIND.STOP),
        (S.NOT_AUTHORIZED, auth(AuthorizationState.NO_AUTORIZADO, 39), KIND.NEEDS_FIX),
        (S.NOT_AUTHORIZED, auth(AuthorizationState.NO_AUTORIZADO, 46), KIND.STOP),
        (S.NOT_AUTHORIZED, auth(AuthorizationState.NO_AUTORIZADO, 57), KIND.STOP),
        (S.NOT_AUTHORIZED, auth(AuthorizationState.NO_AUTORIZADO, 50), KIND.NEEDS_FIX),
        (S.NOT_AUTHORIZED, auth(AuthorizationState.NO_AUTORIZADO), KIND.STOP),
        (S.NOT_AUTHORIZED, None, KIND.STOP),
    ],
)
def test_next_action_for_immediate_states(state, last, kind):
    step = next_action(state, last, 0, T0)
    assert step.kind is kind
    assert step.run_at is None


def test_needs_fix_and_stop_carry_the_blocking_errors():
    step = next_action(S.REJECTED, devuelta(35, 52, 60), 0, T0)
    assert [e.code for e in step.errors] == [35, 52]  # warnings are not blockers
    assert all(e.action is Action.FIX_DOCUMENT for e in step.errors)
    step = next_action(S.REJECTED, devuelta(999), 0, T0)
    assert step.errors[0].code is None
    assert step.reason


@pytest.mark.parametrize("state", [S.SENT, S.PENDING, S.ERROR_TRANSIENT])
@pytest.mark.parametrize("attempts", range(len(BACKOFF_SECONDS) + 3))
def test_waiting_states_back_off_exponentially_and_cap(state, attempts):
    delay = timedelta(seconds=BACKOFF_SECONDS[min(attempts, len(BACKOFF_SECONDS) - 1)])
    last_attempt = T0
    before = next_action(
        state, UNAVAILABLE, attempts, T0, since=T0, last_attempt_at=last_attempt
    )
    assert (before.kind, before.then, before.run_at) == (
        KIND.WAIT_UNTIL,
        KIND.QUERY,
        T0 + delay,
    )
    after = next_action(
        state, UNAVAILABLE, attempts, T0 + delay, since=T0, last_attempt_at=last_attempt
    )
    assert (after.kind, after.run_at) == (KIND.QUERY, None)


def test_backoff_is_5s_15s_60s_5m_15m_1h():
    assert BACKOFF_SECONDS == (5, 15, 60, 300, 900, 3600)


def test_without_a_previous_attempt_the_query_is_immediate():
    assert next_action(S.SENT, RECIBIDA, 0, T0).kind is KIND.QUERY


def test_43_is_queried_immediately_never_resent():
    step = next_action(S.PENDING, devuelta(43), 0, T0, since=T0, last_attempt_at=T0)
    assert step.kind is KIND.QUERY
    # after the first query it falls back to normal backoff
    step = next_action(
        S.PENDING,
        auth(AuthorizationState.EN_PROCESO),
        1,
        T0,
        since=T0,
        last_attempt_at=T0,
    )
    assert step.kind is KIND.WAIT_UNTIL


@pytest.mark.parametrize("state", [S.SENT, S.PENDING, S.ERROR_TRANSIENT])
def test_stops_after_24h_without_resending_or_renumbering(state):
    step = next_action(
        state,
        UNAVAILABLE,
        30,
        T0 + MAX_PENDING + timedelta(seconds=1),
        since=T0,
        last_attempt_at=T0,
    )
    assert step.kind is KIND.STOP
    assert "24" in step.reason
    boundary = next_action(
        state, UNAVAILABLE, 30, T0 + MAX_PENDING, since=T0, last_attempt_at=T0
    )
    assert boundary.kind is not KIND.STOP


def test_transient_error_after_send_queries_before_any_resend():
    state = on_send_result(S.SIGNED, UNAVAILABLE)
    assert state is S.ERROR_TRANSIENT
    step = next_action(
        state, UNAVAILABLE, 0, T0 + timedelta(seconds=5), since=T0, last_attempt_at=T0
    )
    assert step.kind is KIND.QUERY
    # only a negative query result re-opens sending
    assert on_query_result(state, NOT_FOUND) is S.SIGNED
    assert next_action(S.SIGNED, NOT_FOUND, 0, T0).kind is KIND.SEND


def test_since_defaults_to_now_so_the_function_stays_pure():
    a = next_action(S.PENDING, None, 3, T0)
    b = next_action(S.PENDING, None, 3, T0)
    assert a == b
    assert a.kind is KIND.QUERY


def test_never_asks_for_a_new_access_key_or_sequential():
    # Every step kind is one of the known kinds: there is deliberately no RENUMBER.
    assert {k.name for k in StepKind} == {
        "SIGN", "SEND", "QUERY", "WAIT_UNTIL", "NEEDS_FIX", "STOP", "DONE",
    }  # fmt: skip


def test_full_happy_path():
    state = mark_signed(S.DRAFT)
    state = on_send_result(state, RECIBIDA)
    state = on_query_result(state, auth(AuthorizationState.EN_PROCESO))
    state = on_query_result(state, AUTORIZADO)
    assert state is S.AUTHORIZED


def test_fix_and_resend_path_keeps_same_key():
    state = on_send_result(S.SIGNED, devuelta(35))
    assert next_action(state, devuelta(35), 0, T0).kind is KIND.NEEDS_FIX
    state = mark_signed(state)
    assert next_action(state, None, 0, T0).kind is KIND.SEND
