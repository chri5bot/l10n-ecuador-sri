"""Map the posted records of one month to the lines of the core tax-form engine.

The core owns every SRI rule (``sri_ec.tax_forms``: casilleros, totals, credit notes,
retention code map); this module only reads Odoo records and normalises them into
``TaxFormLine``. Sources of a line, in order of trust:

* **Tax tags** of the ``l10n_ec`` chart (``"+<casillero> (Reporte 10x)"``, Odoo 16 keeps
  a sign prefix, Odoo 19 does not) on the move lines of invoices, bills and their credit
  notes. Odoo 19 reports the sales tags negated and Odoo 16 does not; here the direction
  of each line is read from its balance, never from the sign of the report formula or of
  the tag.
* **Our own mapping** for IVA taxes whose repartition lines carry no tag of the 104
  (custom taxes): tax group type and ``l10n_ec_sri_percentage_code`` through
  ``sri_ec.taxmap.resolve_tax``. Each such tax is listed as a warning.
* **Retention code** for the income tax withholdings (form 103), whether they come from
  the rows of a withholding entry issued by the wizard or from a withholding tax applied
  in the bill lines: ``sri_ec.tax_forms.casillero_for_code``. The tags of those taxes
  are never trusted (Odoo 16 still maps 343B and 323O to their pre-2026 casilleros and
  Odoo 19 tags the retained half of 323O with 372 instead of 373); they are only the
  fallback for the codes the core cannot place (payments abroad).
* **Percentage** for the IVA withheld to suppliers (casilleros 721-731) of a withholding
  entry issued by the wizard.

A document the SRI portal voided is not a document: it is left out. Anything the
collector cannot place is reported in ``Collected.warnings`` instead of being dropped
silently.
"""

import calendar
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from odoo import _
from sri_ec.catalogs import RetentionTax
from sri_ec.documents import normalize_rate
from sri_ec.tax_forms import (
    FORM_103,
    FORM_104,
    FormResult,
    TaxFormError,
    TaxFormLine,
    casillero_for_code,
    compute_form,
)
from sri_ec.tax_forms.model import CREDIT_NOTE_TYPES
from sri_ec.taxmap import IVA_BY_GROUP, TaxMappingError, resolve_tax

from .mapping import money

FORMS = {"104": FORM_104, "103": FORM_103}
# Odoo 16 creates two tags per report line, "+411 (Reporte 104)" and "-411 ...".
TAG = re.compile(r"^[+-]?(\w+) \(Reporte (103|104)\)$")
SALE_MOVES = ("out_invoice", "out_refund")
INVOICE_MOVES = SALE_MOVES + ("in_invoice", "in_refund")
WITHHOLD_INCOME = "withhold_income_purchase"
WITHHOLD_GROUPS = (
    WITHHOLD_INCOME,
    "withhold_vat_purchase",
    "withhold_vat_sale",
    "withhold_income_sale",
)
# Tabla 11 percentage of the IVA withheld to suppliers -> casillero of the 104.
VAT_WITHHELD_CASILLERO = {
    Decimal("10"): "721",
    Decimal("20"): "723",
    Decimal("30"): "725",
    Decimal("50"): "727",
    Decimal("70"): "729",
    Decimal("100"): "731",
}
MAX_LISTED = 25


@dataclass
class Collected:
    """The normalised lines of one form and period, with what could not be placed."""

    form: str
    year: int
    month: int
    lines: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def catalog(self):
        return FORMS[self.form]


def compute_collected(collected, manual=None) -> FormResult:
    """The core result of ``collected`` with the typed-in ``manual`` casilleros."""
    return compute_form(
        collected.catalog, collected.year, collected.month, collected.lines, manual
    )


def lines_to_json(lines) -> str:
    """Serialise ``TaxFormLine`` values, so a stored return can be recomputed."""
    return json.dumps(
        [
            {
                "casillero": line.casillero,
                "base": str(line.base),
                "amount": str(line.amount),
                "doc_type": line.doc_type,
                "sign": line.sign,
                "move_ref": line.move_ref,
                "code": line.code,
                "description": line.description,
            }
            for line in lines
        ]
    )


def lines_from_json(text) -> list:
    return [
        TaxFormLine(
            item["casillero"],
            Decimal(item["base"]),
            Decimal(item["amount"]),
            item["doc_type"],
            item["sign"],
            item["move_ref"],
            item["code"],
            item["description"],
        )
        for item in json.loads(text or "[]")
    ]


def aml_ids(contributions) -> set:
    """Ids of the move lines a casillero's contributions point at."""
    found = set()
    for contribution in contributions:
        ref = contribution.line.move_ref
        # A tax line also reaches the base casillero of its group with a zero value.
        if ref.startswith("aml:") and contribution.value:
            found.add(int(ref.split(":", 1)[1]))
    return found


class _Roles:
    """casillero code -> ((group, role), ...) of a catalog, ``role`` gross/net/tax."""

    def __init__(self, catalog):
        self.index = {}
        for group in catalog.groups:
            for role in ("gross", "net", "tax"):
                code = getattr(group, role)
                if code:
                    self.index.setdefault(code, []).append((group, role))


_ROLES = {form: _Roles(catalog) for form, catalog in FORMS.items()}


class TaxFormCollector:
    """Reads one month of one company for form 104 or 103."""

    def __init__(self, company, form, year, month):
        if form not in FORMS:
            raise ValueError("unknown tax form %r" % form)
        if not 1 <= month <= 12:
            raise ValueError("month must be 1-12, not %r" % month)
        self.company = company
        self.env = company.env
        self.form = form
        self.catalog = FORMS[form]
        self.roles = _ROLES[form]
        self.year = year
        self.month = month
        self.first = date(year, month, 1)
        self.last = date(year, month, calendar.monthrange(year, month)[1])
        self.lines = []
        self._warnings = {}
        self._tagged_taxes = {}

    # --- entry point -----------------------------------------------------------------

    def collect(self):
        self.lines = []
        self._warnings = {}
        for move in self._moves(INVOICE_MOVES):
            if self._voided(move):
                continue
            for line in move.line_ids:
                if line.display_type == "tax" and line.tax_line_id:
                    self._tax_line(move, line)
                elif line.display_type == "product" and self.form == "104":
                    self._product_line(move, line)
        self._withholding_entries()
        if self.form == "104":
            self._misc_entries()
        warnings = []
        for message, count in self._warnings.items():
            warnings.append(message if count == 1 else "%s (x%s)" % (message, count))
        return Collected(self.form, self.year, self.month, self.lines, warnings)

    # --- queries ---------------------------------------------------------------------

    def _moves(self, move_types):
        return self.env["account.move"].search(
            [
                ("company_id", "=", self.company.id),
                ("date", ">=", self.first),
                ("date", "<=", self.last),
                ("state", "=", "posted"),
                ("move_type", "in", list(move_types)),
            ],
            order="date, id",
        )

    @staticmethod
    def _voided(move):
        """Documents voided in the SRI portal do not exist for the SRI."""
        return move.l10n_ec_sri_document_id.state == "voided"

    def _warn(self, message):
        self._warnings[message] = self._warnings.get(message, 0) + 1

    def _misc_entries(self):
        """Hand-made entries with tax tags are not part of the form: say so."""
        count = self.env["account.move.line"].search_count(
            [
                ("company_id", "=", self.company.id),
                ("parent_state", "=", "posted"),
                ("date", ">=", self.first),
                ("date", "<=", self.last),
                ("move_id.move_type", "=", "entry"),
                ("move_id.l10n_ec_withhold_origin_id", "=", False),
                ("tax_tag_ids.name", "like", "(Reporte %s)" % self.form),
            ]
        )
        if count:
            self._warn(
                _(
                    "%s journal items of miscellaneous entries carry tax tags of the "
                    "form and are not included.",
                    count,
                )
            )

    # --- amounts ---------------------------------------------------------------------

    @staticmethod
    def _effect(move, line, tax=None):
        """What the line adds to its casillero (negative: it reduces it).

        Sales are credits (negative balances), purchases debits; the withholding
        taxes run the other way round (a customer's withholding is a debit in a sale).
        Credit notes come out negative by themselves.
        """
        value = money(-line.balance if move.move_type in SALE_MOVES else line.balance)
        if tax is not None and tax.tax_group_id.l10n_ec_type in WITHHOLD_GROUPS:
            value = -value
        return value

    def _doc_type(self, move, effect):
        code = move.l10n_latam_document_type_id.code or ""
        if effect < 0:
            return code if code in CREDIT_NOTE_TYPES else "04"
        return "01" if code in CREDIT_NOTE_TYPES or not code else code

    def _line(self, move, line, group, base, amount, effect, description, code=""):
        doc_type = self._doc_type(move, effect)
        self.lines.append(
            TaxFormLine.of(
                group.key,
                Decimal(abs(base)),
                Decimal(abs(amount)),
                doc_type=doc_type,
                move_ref="aml:%s" % line.id,
                code=code,
                description=("%s: %s" % (move.display_name, description))[:200],
            )
        )

    def _valid(self, code):
        try:
            self.catalog.casillero(code, self.first)
        except TaxFormError:
            return False
        return True

    # --- tags (form 104) -------------------------------------------------------------

    def _tag_codes(self, tags):
        return [
            match.group(1)
            for match in (TAG.match(name) for name in tags.mapped("name"))
            if match and match.group(2) == self.form
        ]

    def _tagged(self, tax, refund):
        """Does the tax carry a tag of this form on the repartition of its documents?"""
        key = (tax.id, refund)
        if key not in self._tagged_taxes:
            repartition = (
                tax.refund_repartition_line_ids
                if refund
                else tax.invoice_repartition_line_ids
            )
            self._tagged_taxes[key] = bool(self._tag_codes(repartition.tag_ids))
        return self._tagged_taxes[key]

    def _by_tags(self, move, line, tax=None):
        """Route a tagged line to the groups its tags name. True when it had tags."""
        codes = self._tag_codes(line.tax_tag_ids)
        if not codes:
            return False
        effect = self._effect(move, line, tax)
        groups = {}
        for code in codes:
            placed = False
            for group, role in self.roles.index.get(code, ()):
                if not self._valid(code):
                    continue
                placed = True
                flags = groups.setdefault(group.key, [group, False, False])
                flags[1 if role != "tax" else 2] = True
            if not placed:
                self._warn(
                    _(
                        "Tag %(code)s (Reporte %(form)s) is not a casillero of the "
                        "form on this period: ignored.",
                        code=code,
                        form=self.form,
                    )
                )
        for group, is_base, is_tax in groups.values():
            self._line(
                move,
                line,
                group,
                effect if is_base else 0,
                effect if is_tax else 0,
                effect,
                tax.name if tax else line.name or "",
            )
        return True

    # --- invoices and bills ----------------------------------------------------------

    def _tax_line(self, move, line):
        tax = line.tax_line_id
        kind = tax.tax_group_id.l10n_ec_type
        if kind == WITHHOLD_INCOME:
            if self.form == "103":
                self._income_tax_line(move, line, tax)
            return
        if self.form != "104":
            return
        if self._by_tags(move, line, tax):
            return
        if kind in IVA_BY_GROUP:
            self._fallback(move, line, tax, is_base=False)

    def _product_line(self, move, line):
        refund = move.move_type.endswith("refund")
        if line.tax_tag_ids:
            self._by_tags(move, line)
        for tax in line.tax_ids:
            if tax.tax_group_id.l10n_ec_type in IVA_BY_GROUP and not self._tagged(
                tax, refund
            ):
                self._fallback(move, line, tax, is_base=True)

    def _fallback(self, move, line, tax, is_base):
        """Our own mapping of an IVA tax without 104 tags."""
        sale = move.move_type in SALE_MOVES
        try:
            resolved = resolve_tax(
                tax.tax_group_id.l10n_ec_type,
                tax.amount,
                tax.amount_type,
                percentage_override=tax.l10n_ec_sri_percentage_code or "",
                name=tax.name,
            )
        except TaxMappingError as exc:
            self._warn(str(exc))
            return
        key = self._fallback_key(resolved, sale, tax)
        group = self.catalog.group(key)
        if not self._valid(group.gross or group.net):
            key = "401" if sale else "500"
            group = self.catalog.group(key)
        effect = self._effect(move, line, tax)
        if not is_base and not group.tax:
            return
        self._line(
            move,
            line,
            group,
            effect if is_base else 0,
            0 if is_base else effect,
            effect,
            tax.name,
        )
        self._warn(
            _(
                "Tax %(tax)s has no tags of the form 104: mapped to casillero "
                "%(casillero)s by its tax group.",
                tax=tax.name,
                casillero=group.gross or group.net,
            )
        )

    def _fallback_key(self, resolved, sale, tax):
        percentage = resolved.percentage_code
        five = tax.tax_group_id.l10n_ec_type == "vat05" or percentage == "5"
        if percentage == "6":  # no objeto de IVA
            return "431" if sale else "531"
        if percentage == "7":  # exento
            return "431" if sale else "532"
        if percentage == "0":
            return "405" if sale else "507"
        if percentage == "8":
            return "410" if sale else "530"
        if five:
            return "425" if sale else "540"
        return "401" if sale else "500"

    # --- income tax withholdings (form 103) ---------------------------------------

    def _income_tax_line(self, move, line, tax):
        """A withholding tax applied in the lines of a bill, mapped by its code."""
        effect = self._effect(move, line, tax)
        base = money(abs(line.tax_base_amount))
        self._income(
            move,
            line,
            tax,
            (tax.l10n_ec_code_ats or "").strip(),
            base,
            abs(effect),
            effect,
        )

    def _income(self, move, line, tax, code, base, amount, effect):
        group = self._income_group(tax, code)
        if group is None:
            self._warn(
                _(
                    "Retention code %(code)s (%(tax)s) has no casillero in the 103: "
                    "left out.",
                    code=code,
                    tax=tax.name,
                )
            )
            return
        if amount and not group.tax:
            self._warn(
                _(
                    "Retention code %(code)s withheld %(amount)s but its casillero "
                    "%(casillero)s has no valor retenido in the 2026 guide: only the "
                    "base is counted.",
                    code=code,
                    amount=amount,
                    casillero=group.net,
                )
            )
            amount = Decimal(0)
        self._line(move, line, group, base, amount, effect, tax.name, code=code)

    def _income_group(self, tax, code):
        try:
            return self.catalog.group(casillero_for_code(code))
        except TaxFormError:  # pylint: disable=except-pass
            pass
        # Payments abroad (the casillero depends on the tax regime), ambiguous codes:
        # the tags of the tax are the only hint there is.
        for rep in tax.invoice_repartition_line_ids:
            if rep.repartition_type != "tax":
                continue
            for tag in self._tag_codes(rep.tag_ids):
                for group, role in self.roles.index.get(tag, ()):
                    if role == "tax" and self._valid(tag):
                        return group
        return None

    def _withholding_entries(self):
        """Withholding entries issued with the wizard: rows with code, base, amount."""
        rows = self.env["l10n_ec.sri.withhold.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("move_id.state", "=", "posted"),
                ("move_id.date", ">=", self.first),
                ("move_id.date", "<=", self.last),
            ],
            order="move_id, sequence, id",
        )
        used = {}
        for row in rows:
            move = row.move_id
            if self._voided(move):
                continue
            line = self._credit_line(move, row, used.setdefault(move.id, set()))
            amount = money(row.amount)
            if row.kind == RetentionTax.RENTA.value and self.form == "103":
                self._income(
                    move, line, row.tax_id, row.code, money(row.base), amount, amount
                )
            elif row.kind == RetentionTax.IVA.value and self.form == "104":
                self._vat_withheld(move, line, row, amount)

    def _vat_withheld(self, move, line, row, amount):
        casillero = VAT_WITHHELD_CASILLERO.get(normalize_rate(row.rate))
        if casillero is None or not self._valid(casillero):
            self._warn(
                _(
                    "%(move)s withholds %(rate)s%% of the IVA: no casillero for that "
                    "percentage.",
                    move=move.display_name,
                    rate=row.rate,
                )
            )
            return
        self._line(
            move,
            line,
            self.catalog.group(casillero),
            0,
            amount,
            amount,
            row.tax_id.name,
            code=row.code,
        )

    @staticmethod
    def _credit_line(move, row, used):
        """The credit line of the entry that holds a row's withheld amount."""
        credits = move.line_ids.filtered(lambda line: line.credit > 0)
        free = credits.filtered(lambda line: line.id not in used)
        exact = free.filtered(lambda line: abs(line.credit - row.amount) < 0.005)
        chosen = (exact or free or credits)[:1]
        used.add(chosen.id)
        return chosen
