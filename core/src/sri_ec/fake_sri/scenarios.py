"""Scenario definitions and the thread-safe state of the fake SRI."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

AUTHORIZED = "authorized"
RETURNED_35 = "returned_35"
RETURNED_43 = "returned_43"
NOT_AUTHORIZED_39 = "not_authorized_39"
PROCESSING_70 = "processing_70"
TIMEOUT = "timeout"
SERVER_ERROR_500 = "server_error_500"

SCENARIOS = (
    AUTHORIZED,
    RETURNED_35,
    RETURNED_43,
    NOT_AUTHORIZED_39,
    PROCESSING_70,
    TIMEOUT,
    SERVER_ERROR_500,
)

DEFAULT_QUERIES = 2  # processing_70: EN PROCESO answers before AUTORIZADO
DEFAULT_DELAY = 35.0  # timeout: seconds to sleep (longer than the client's 30 s read)


@dataclass
class Rule:
    scenario: str = AUTHORIZED
    times: int | None = None  # None = until replaced; N = N requests, then default
    queries: int = DEFAULT_QUERIES
    delay: float = DEFAULT_DELAY

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "times": self.times,
            "queries": self.queries,
            "delay": self.delay,
        }


def parse_rule(spec: Any) -> Rule:
    """Build a Rule from a scenario name or ``{"scenario": ..., **options}``."""
    if isinstance(spec, str):
        spec = {"scenario": spec}
    if not isinstance(spec, dict):
        raise ValueError("scenario must be a name or an object")
    name = spec.get("scenario")
    if name not in SCENARIOS:
        raise ValueError(f"unknown scenario {name!r}; expected one of {SCENARIOS}")
    rule = Rule(scenario=name)
    for field_name, kind, minimum in (
        ("times", int, 1),
        ("queries", int, 0),
        ("delay", (int, float), 0),
    ):
        if field_name in spec and spec[field_name] is not None:
            value = spec[field_name]
            if (
                isinstance(value, bool)
                or not isinstance(value, kind)
                or value < minimum
            ):
                raise ValueError(f"{field_name} must be a number >= {minimum}")
            setattr(rule, field_name, value)
    return rule


@dataclass
class Record:
    xml: bytes
    signed: bool
    scenario: str
    queries_needed: int = 0
    queries_seen: int = 0
    authorized_at: datetime | None = None


@dataclass
class State:
    default: Rule = field(default_factory=Rule)
    rules: dict[str, Rule] = field(default_factory=dict)
    records: dict[str, Record] = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def take_rule(self, access_key: str) -> Rule:
        """Rule for a request (key beats ``*`` beats default); consumes ``times``."""
        with self.lock:
            for key in (access_key, "*"):
                rule = self.rules.get(key)
                if rule is None:
                    continue
                snapshot = Rule(**rule.as_dict())
                if rule.times is not None:
                    rule.times -= 1
                    if rule.times <= 0:
                        del self.rules[key]
                return snapshot
            return self.default

    def register_voucher(self, access_key: str, xml: bytes, authorized: bool) -> None:
        """Serve a supplier voucher under an arbitrary access key.

        ``authorized=False`` answers NO AUTORIZADO (the existing signature-rejected
        answer), as the SRI does for a voucher that was voided or rejected.
        """
        with self.lock:
            self.records[access_key] = Record(
                xml=xml, signed=authorized, scenario=AUTHORIZED
            )

    def reset(self) -> None:
        with self.lock:
            self.rules.clear()
            self.records.clear()
