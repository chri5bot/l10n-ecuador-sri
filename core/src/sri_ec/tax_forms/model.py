"""Data model of the SRI tax forms (104 IVA, 103 retenciones en la fuente).

A *catalog* lists the casilleros of one form: what each one is (label and
concept number from the SRI XML/JSON guide), how it gets its value (summed from
document lines, computed from a formula, or typed in) and from when it exists.
Pure Python, no Odoo imports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum

ZERO = Decimal("0.00")
# Tabla 4 document types that reduce what they modify (nota de crédito, and the one
# issued for a reimbursement): their lines carry ``sign == -1``.
CREDIT_NOTE_TYPES = ("04", "47")


class TaxFormError(ValueError):
    """Invalid catalog, line or formula."""


class Kind(str, Enum):
    GROSS = "gross"  # summed from lines, credit notes excluded (valor bruto)
    NET = "net"  # summed from lines, credit notes subtract (valor neto; 103 base)
    TAX = "tax"  # summed from lines (impuesto; 103 valor retenido)
    TOTAL = "total"  # computed from a formula
    MANUAL = "manual"  # typed in by the taxpayer (counters, carry-overs, payments)


class Source(str, Enum):
    """Where a total's formula comes from."""

    GUIDE = "guide"  # stated or shown by a worked example in an SRI document
    FORM_FORMULA = "form-formula"  # printed on the official Excel form
    FORM_LAYOUT = "form-layout"  # fixed by the layout of the official Excel form
    INFERRED = "inferred"  # derived from the label and order of the form: unverified


@dataclass(frozen=True)
class Casillero:
    code: str
    label: str
    concept: str | None  # Table 1 concept number; None when Table 1 lacks the row
    kind: Kind
    formula: str | None = None  # TOTAL only, see ``formula.py``
    source: Source | None = None  # TOTAL, or MANUAL with a default
    default: str | None = None  # MANUAL only: formula used when nothing is typed
    valid_from: date | None = None
    valid_until: date | None = None

    def __post_init__(self) -> None:
        if (self.kind is Kind.TOTAL) != bool(self.formula):
            raise TaxFormError(f"{self.code}: only totals carry a formula")
        if self.kind is Kind.TOTAL and self.source is None:
            raise TaxFormError(f"{self.code}: a total must name its formula source")
        if self.source is not None and self.kind is not Kind.TOTAL and not self.default:
            raise TaxFormError(
                f"{self.code}: only formulas (totals, defaults) have a source"
            )
        if self.default and self.kind is not Kind.MANUAL:
            raise TaxFormError(f"{self.code}: only manual casilleros have a default")

    def valid_on(self, on: date) -> bool:
        if self.valid_from and on < self.valid_from:
            return False
        return not (self.valid_until and on > self.valid_until)

    def overlaps(self, other: Casillero) -> bool:
        """Whether both are valid on some common date."""
        if (
            self.valid_until
            and other.valid_from
            and self.valid_until < other.valid_from
        ):
            return False
        return not (
            other.valid_until
            and self.valid_from
            and other.valid_until < self.valid_from
        )


@dataclass(frozen=True)
class LineGroup:
    """The casilleros one document line feeds.

    ``key`` is what a ``TaxFormLine`` names. A line adds its base to ``gross``
    (unless it is a credit note) and, signed, to ``net``; its amount, signed, goes
    to ``tax``. In the 103 ``net`` is the base imponible and ``tax`` the valor
    retenido.
    """

    key: str
    gross: str | None = None
    net: str | None = None
    tax: str | None = None


@dataclass(frozen=True)
class TaxFormLine:
    """One document's contribution to a form, already normalised by an adapter.

    ``casillero`` names a ``LineGroup`` (see the catalog). ``base`` and ``amount`` are
    magnitudes of the document (never negative): a credit note carries ``sign == -1``
    and the engine subtracts it from net casilleros and leaves it out of gross ones.
    ``code`` is the SRI retention code (103), ``move_ref`` the source document for
    drill-down.
    """

    casillero: str
    base: Decimal
    amount: Decimal
    doc_type: str = "01"
    sign: int = 1
    move_ref: str = ""
    code: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        for name in ("base", "amount"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise TaxFormError(f"{self.casillero}: {name} must be a finite Decimal")
            if value < 0:
                raise TaxFormError(f"{self.casillero}: {name} is negative: {value}")
        if self.sign not in (1, -1):
            raise TaxFormError(f"{self.casillero}: sign must be 1 or -1")
        if (self.doc_type in CREDIT_NOTE_TYPES) != (self.sign == -1):
            raise TaxFormError(
                f"{self.casillero}: document type {self.doc_type}: a credit note has "
                "sign -1 and any other document +1"
            )

    @classmethod
    def of(
        cls,
        casillero: str,
        base: Decimal,
        amount: Decimal,
        *,
        doc_type: str = "01",
        move_ref: str = "",
        code: str = "",
        description: str = "",
    ) -> TaxFormLine:
        """Build a line taking the sign from the document type."""
        sign = -1 if doc_type in CREDIT_NOTE_TYPES else 1
        return cls(casillero, base, amount, doc_type, sign, move_ref, code, description)


@dataclass(frozen=True)
class FormCatalog:
    form: str
    casilleros: tuple[Casillero, ...]
    groups: tuple[LineGroup, ...]
    by_code: Mapping[str, Casillero] = field(init=False, repr=False, compare=False)
    group_by_key: Mapping[str, LineGroup] = field(init=False, repr=False, compare=False)
    variants: Mapping[str, tuple[Casillero, ...]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        from .formula import references

        # A code may repeat when the rows are valid in disjoint windows (a formula
        # that changed on a date); ``by_code`` keeps the last one listed.
        by_code = {}
        for casillero in self.casilleros:
            if any(
                other.code == casillero.code and other.overlaps(casillero)
                for other in by_code.get(casillero.code, ())
            ):
                raise TaxFormError(f"duplicate casillero {casillero.code}")
            by_code.setdefault(casillero.code, []).append(casillero)
        variants = {code: tuple(rows) for code, rows in by_code.items()}
        by_code = {code: rows[-1] for code, rows in variants.items()}
        group_by_key = {}
        for group in self.groups:
            if group.key in group_by_key:
                raise TaxFormError(f"duplicate group {group.key}")
            group_by_key[group.key] = group
        object.__setattr__(self, "variants", variants)
        object.__setattr__(self, "by_code", by_code)
        object.__setattr__(self, "group_by_key", group_by_key)
        for casillero in self.casilleros:
            for text in (casillero.formula, casillero.default):
                for ref in references(text) if text else ():
                    if ref not in by_code:
                        raise TaxFormError(f"{casillero.code}: unknown casillero {ref}")
        self._check_acyclic()

    def _check_acyclic(self) -> None:
        from .formula import references

        state: dict = {}

        def visit(code: str) -> None:
            if state.get(code) == "done":
                return
            if state.get(code) == "open":
                raise TaxFormError(f"formula cycle through casillero {code}")
            state[code] = "open"
            for casillero in self.variants[code]:
                for text in (casillero.formula, casillero.default):
                    for ref in references(text) if text else ():
                        visit(ref)
            state[code] = "done"

        for code in self.by_code:
            visit(code)

    def casillero(self, code: str, on: date | None = None) -> Casillero:
        """The casillero ``code``; with ``on``, the variant valid on that date."""
        try:
            if on is None:
                return self.by_code[code]
            for casillero in self.variants[code]:
                if casillero.valid_on(on):
                    return casillero
        except KeyError:
            raise TaxFormError(f"form {self.form} has no casillero {code}") from None
        raise TaxFormError(f"form {self.form} has no casillero {code} on {on}")

    def group(self, key: str) -> LineGroup:
        try:
            return self.group_by_key[key]
        except KeyError:
            raise TaxFormError(f"form {self.form} has no line group {key}") from None

    def at(self, on: date) -> tuple[Casillero, ...]:
        """The casilleros the form has on a date (a period is its first day)."""
        return tuple(c for c in self.casilleros if c.valid_on(on))
