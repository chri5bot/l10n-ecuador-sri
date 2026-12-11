"""Fetch a received voucher from the SRI by access key (S5)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from sri_ec.access_key import is_valid_access_key
from sri_ec.sri_client import (
    AuthorizationState,
    Message,
    SriClient,
    SriUnavailable,
)

from .model import MalformedVoucherError, ReceivedVoucher
from .parser import parse_received_voucher


class FetchStatus(str, Enum):
    AUTHORIZED = "authorized"
    NOT_AUTHORIZED = "not_authorized"  # NO AUTORIZADO, voided or rejected
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"  # timeout, outage or still EN PROCESO: retry later


@dataclass(frozen=True)
class FetchResult:
    status: FetchStatus
    access_key: str
    voucher: ReceivedVoucher | None = None
    messages: tuple[Message, ...] = ()
    error: str | None = None

    @property
    def retryable(self) -> bool:
        return self.status is FetchStatus.UNAVAILABLE


def fetch_received(client: SriClient, access_key: str) -> FetchResult:
    """Ask the SRI for ``access_key`` and map the answer.

    Raises ``ValueError`` for a malformed key and a
    :class:`~sri_ec.received.ReceivedVoucherError` when the SRI authorizes a voucher
    that cannot be read (or whose key differs from the one asked).
    """
    if not is_valid_access_key(access_key):
        raise ValueError(f"not a valid access key: {access_key!r}")
    try:
        result = client.authorize(access_key)
    except SriUnavailable as exc:
        return FetchResult(FetchStatus.UNAVAILABLE, access_key, error=str(exc))
    auth = result.latest
    if auth is None:
        return FetchResult(FetchStatus.NOT_FOUND, access_key)
    if auth.state is AuthorizationState.EN_PROCESO:
        return FetchResult(
            FetchStatus.UNAVAILABLE,
            access_key,
            messages=auth.messages,
            error="the SRI is still processing this voucher",
        )
    if auth.state is not AuthorizationState.AUTORIZADO:
        return FetchResult(
            FetchStatus.NOT_AUTHORIZED, access_key, messages=auth.messages
        )
    if not auth.voucher_xml:
        raise MalformedVoucherError("authorized answer carries no voucher")
    voucher = parse_received_voucher(auth.voucher_xml)
    if voucher.access_key != access_key:
        raise MalformedVoucherError(
            f"the SRI returned the voucher of {voucher.access_key}, not {access_key}"
        )
    return FetchResult(
        FetchStatus.AUTHORIZED, access_key, voucher=voucher, messages=auth.messages
    )
