"""Typed results of the SRI web services (Ficha técnica v2.34, section 7.2.3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class ReceptionState(str, Enum):
    RECIBIDA = "RECIBIDA"
    DEVUELTA = "DEVUELTA"


class AuthorizationState(str, Enum):
    AUTORIZADO = "AUTORIZADO"
    NO_AUTORIZADO = "NO AUTORIZADO"
    EN_PROCESO = "EN PROCESO"


@dataclass(frozen=True)
class Message:
    """One ``mensaje`` of a response (identificador, mensaje, informacionAdicional)."""

    identifier: str
    message: str
    additional_info: str | None = None
    type: str = "ERROR"  # ERROR | ADVERTENCIA

    @property
    def is_error(self) -> bool:
        return self.type.upper() != "ADVERTENCIA"


@dataclass(frozen=True)
class ReceptionVoucher:
    access_key: str
    messages: tuple[Message, ...] = ()


@dataclass(frozen=True)
class ReceptionResult:
    state: ReceptionState
    vouchers: tuple[ReceptionVoucher, ...] = ()

    @property
    def received(self) -> bool:
        return self.state is ReceptionState.RECIBIDA

    @property
    def messages(self) -> tuple[Message, ...]:
        return tuple(m for v in self.vouchers for m in v.messages)


@dataclass(frozen=True)
class Authorization:
    state: AuthorizationState
    authorization_number: str | None = None
    authorized_at: datetime | None = None
    environment: str | None = None
    voucher_xml: str | None = None
    messages: tuple[Message, ...] = ()


@dataclass(frozen=True)
class AuthorizationResult:
    access_key: str
    count: int
    authorizations: tuple[Authorization, ...] = ()

    @property
    def found(self) -> bool:
        """False while the SRI has no record yet (``numeroComprobantes`` = 0)."""
        return bool(self.authorizations)

    @property
    def latest(self) -> Authorization | None:
        """The authorization to act on: AUTORIZADO wins, else the last one listed."""
        for auth in self.authorizations:
            if auth.state is AuthorizationState.AUTORIZADO:
                return auth
        return self.authorizations[-1] if self.authorizations else None


class SriUnavailable(Exception):  # noqa: N818 - public name fixed by the design
    """The SRI could not give a usable answer (never an ambiguous result).

    ``kind``: ``timeout`` | ``connection`` | ``http`` | ``malformed``. The document
    may or may not have reached the SRI: callers must query before resending.
    """

    def __init__(self, message: str, kind: str = "connection"):
        super().__init__(message)
        self.kind = kind
