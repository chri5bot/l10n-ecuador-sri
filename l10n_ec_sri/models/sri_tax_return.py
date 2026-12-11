import re
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_is_zero
from odoo.tools.misc import formatLang
from sri_ec.ats import AtsError
from sri_ec.tax_forms import (
    DiscrepancyKind,
    Kind,
    TaxFormError,
    cross_check,
)

from ..tools.ats import AtsCollector
from ..tools.tax_forms import (
    Collected,
    TaxFormCollector,
    aml_ids,
    compute_collected,
    lines_from_json,
    lines_to_json,
)

MONTHS = [
    ("01", "January"),
    ("02", "February"),
    ("03", "March"),
    ("04", "April"),
    ("05", "May"),
    ("06", "June"),
    ("07", "July"),
    ("08", "August"),
    ("09", "September"),
    ("10", "October"),
    ("11", "November"),
    ("12", "December"),
]
FORM_CHOICES = [
    ("104", "Form 104 - VAT"),
    ("103", "Form 103 - Income tax withholdings"),
]
SECTIONS = [
    ("data", "Declaration data and counters"),
    ("sales", "Sales"),
    ("purchases", "Purchases"),
    ("settlement", "Tax settlement"),
    ("imports", "Imports and VAT withholdings"),
    ("payment", "Payment"),
    ("residents", "Payments in the country"),
    ("abroad", "Payments abroad"),
    ("total", "Total and payment"),
]
# The first casillero of each section, in the order of Table 1 of the SRI guides.
SECTION_START = {
    "104": (
        ("203", "data"),
        ("401", "sales"),
        ("500", "purchases"),
        ("601", "settlement"),
        ("700", "imports"),
        ("859", "payment"),
    ),
    "103": (("302", "residents"), ("402", "abroad"), ("499", "total")),
}
KINDS = [
    (Kind.GROSS.value, "Gross"),
    (Kind.NET.value, "Net"),
    (Kind.TAX.value, "Tax"),
    (Kind.TOTAL.value, "Total"),
    (Kind.MANUAL.value, "Manual input"),
]
CROSSCHECK_STATES = [
    ("none", "Not checked"),
    ("ok", "Consistent with the ATS"),
    ("differences", "Differences with the ATS"),
    ("error", "Cannot be checked"),
]
DISCREPANCY_KINDS = [
    (DiscrepancyKind.PERIOD.value, "Different period"),
    (DiscrepancyKind.SALES_TAXED_BASE.value, "Sales: taxed base"),
    (DiscrepancyKind.SALES_IVA.value, "Sales: IVA"),
    (DiscrepancyKind.SALES_ZERO_BASE.value, "Sales: 0% base"),
    (DiscrepancyKind.SALES_NOT_SUBJECT.value, "Sales: not subject to IVA"),
    (DiscrepancyKind.IVA_WITHHELD_BY_CUSTOMERS.value, "IVA withheld by customers"),
    (DiscrepancyKind.PURCHASES_TAXED_BASE.value, "Purchases: taxed base"),
    (DiscrepancyKind.PURCHASES_IVA.value, "Purchases: IVA"),
    (DiscrepancyKind.PURCHASES_ZERO_BASE.value, "Purchases: 0% base"),
    (DiscrepancyKind.PURCHASES_NOT_SUBJECT.value, "Purchases: not subject to IVA"),
    (DiscrepancyKind.PURCHASES_EXEMPT.value, "Purchases: exempt from IVA"),
    (DiscrepancyKind.IVA_WITHHELD.value, "IVA withheld to suppliers"),
    (DiscrepancyKind.INCOME_BASE.value, "Income tax: base"),
    (DiscrepancyKind.INCOME_WITHHELD.value, "Income tax: withheld"),
    (DiscrepancyKind.UNMAPPED_CODE.value, "Retention code without casillero"),
]
EDITABLE = {"value", "typed_in"}
RATIO_CASILLEROS = ("563",)
SECTION_ROW = "line_section"


def has_value(code, value):
    """Whether a casillero shows something other than zero (the ratio has 4 digits)."""
    digits = 4 if code in RATIO_CASILLEROS else 2
    return not float_is_zero(value, precision_digits=digits)


class SriTaxReturn(models.Model):
    """The form 104 (IVA) or 103 (income tax withholdings) of one company and month.

    The values come from the core engine (``sri_ec.tax_forms``) fed by the posted
    documents of the period; the normalised lines are stored so manual casilleros can be
    typed in and the totals recomputed without reading the books again.
    """

    _name = "l10n_ec.sri.tax.return"
    _description = "SRI Tax Form (104 / 103)"
    _order = "year desc, month desc, form"

    name = fields.Char(compute="_compute_name", store=True)
    form = fields.Selection(FORM_CHOICES, required=True, default="104")
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
        domain="[('partner_id.country_id.code', '=', 'EC')]",
    )
    # Text, not a number: the web client groups the digits of an integer (2.026 / 2,026).
    year = fields.Char(required=True, default=lambda s: s._default_period()[0])
    month = fields.Selection(
        MONTHS, required=True, default=lambda s: s._default_period()[1]
    )
    state = fields.Selection(
        [("draft", "Draft"), ("computed", "Computed")],
        default="draft",
        readonly=True,
        copy=False,
    )
    computed_on = fields.Datetime(string="Computed on", readonly=True, copy=False)
    lines_json = fields.Text(readonly=True, copy=False)
    warnings = fields.Text(readonly=True, copy=False)
    line_ids = fields.One2many(
        "l10n_ec.sri.tax.return.line",
        "return_id",
        string="Casilleros",
        copy=False,
        domain=[("display_type", "=", False)],
    )
    show_all_lines = fields.Boolean(
        string="Show all casilleros",
        copy=False,
        help="Show every casillero of the form. By default only the ones with a "
        "value are listed.",
    )
    shown_line_ids = fields.One2many(
        "l10n_ec.sri.tax.return.line",
        "return_id",
        string="Casilleros with a value",
        copy=False,
        domain=[("shown", "=", True)],
    )
    all_line_ids = fields.One2many(
        "l10n_ec.sri.tax.return.line",
        "return_id",
        string="All casilleros",
        copy=False,
    )
    code_ids = fields.One2many(
        "l10n_ec.sri.tax.return.code", "return_id", string="By retention code"
    )
    unverified_codes = fields.Char(compute="_compute_unverified_codes")
    crosscheck_state = fields.Selection(
        CROSSCHECK_STATES, default="none", readonly=True, copy=False
    )
    crosscheck_message = fields.Text(readonly=True, copy=False)
    crosschecked_on = fields.Datetime(readonly=True, copy=False)
    discrepancy_ids = fields.One2many(
        "l10n_ec.sri.tax.return.discrepancy", "return_id", string="Discrepancies"
    )

    _period_unique = models.Constraint(
        "UNIQUE(company_id, form, year, month)",
        "There is already a return of this form for that company and month.",
    )

    @api.model
    def _default_period(self):
        """The previous month: the forms are filed the month after."""
        today = fields.Date.context_today(self)
        year, month = (
            (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        )
        return "%04d" % year, "%02d" % month

    @api.depends("form", "year", "month")
    def _compute_name(self):
        for ret in self:
            ret.name = "%s %s-%s" % (ret.form, ret.year, ret.month)

    @api.depends("line_ids.unverified", "line_ids.value")
    def _compute_unverified_codes(self):
        """The inferred totals that carry a value: a zero one has nothing to check."""
        for ret in self:
            lines = ret.line_ids.filtered(
                lambda line: line.unverified and has_value(line.code, line.value)
            )
            codes = lines.sorted("sequence").mapped("code")
            ret.unverified_codes = ", ".join(codes) or False

    @api.constrains("year")
    def _check_year(self):
        for ret in self:
            if not re.fullmatch(r"[0-9]{4}", ret.year or "") or int(ret.year) < 2000:
                raise ValidationError(self.env._("The year must have four digits."))

    # --- access ----------------------------------------------------------------------

    @api.model
    def _check_wizard_access(self, company):
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(
                self.env._("Only accounting managers can use the SRI tax forms.")
            )
        if company not in self.env.companies:
            raise AccessError(
                self.env._("You cannot use the SRI tax forms of %s.", company.name)
            )

    def _check_manager(self):
        for ret in self:
            self._check_wizard_access(ret.company_id)

    def write(self, vals):
        if {"form", "company_id", "year", "month"} & set(vals):
            computed = self.filtered(lambda ret: ret.state == "computed")
            if computed:
                # Another period is another form: the old values no longer apply.
                computed._all_lines().unlink()
                computed.code_ids.sudo().unlink()
                computed.discrepancy_ids.sudo().unlink()
                vals = dict(
                    vals,
                    state="draft",
                    computed_on=False,
                    lines_json=False,
                    warnings=False,
                    crosscheck_state="none",
                    crosscheck_message=False,
                    crosschecked_on=False,
                )
        return super().write(vals)

    # --- compute ---------------------------------------------------------------------

    def _manual_values(self):
        """The typed-in casilleros: code -> Decimal."""
        self.ensure_one()
        return {
            line.code: Decimal(str(line.value))
            for line in self.line_ids
            if line.kind == Kind.MANUAL.value and line.typed_in
        }

    def _result(self):
        """The engine result of the stored lines and the typed-in casilleros."""
        self.ensure_one()
        collected = Collected(
            self.form,
            int(self.year),
            int(self.month),
            lines_from_json(self.lines_json),
        )
        return collected, compute_collected(collected, self._manual_values())

    def _section_of(self, form, code, current):
        for start, section in SECTION_START[form]:
            if start == code:
                return section
        return current

    def action_compute(self):
        """Read the books of the period and fill the casilleros."""
        for ret in self:
            ret._check_manager()
            ret._compute()
        return True

    def _compute(self):
        self.ensure_one()
        company = self.company_id.with_company(self.company_id)
        typed = self._manual_values() if self.state == "computed" else {}
        collected = TaxFormCollector(
            company, self.form, int(self.year), int(self.month)
        ).collect()
        try:
            result = compute_collected(collected, typed)
        except TaxFormError as exc:
            raise UserError(str(exc)) from None
        self.sudo().write(
            {
                "state": "computed",
                "computed_on": fields.Datetime.now(),
                "lines_json": lines_to_json(collected.lines),
                "warnings": "\n".join(collected.warnings) or False,
            }
        )
        self._all_lines().unlink()
        self.code_ids.sudo().unlink()
        self._create_lines(result, collected, typed)
        self._create_codes(result, collected)
        self._run_cross_check(result)

    def _all_lines(self):
        """Every row of the returns, section rows included (``line_ids`` has none)."""
        return (
            self.env["l10n_ec.sri.tax.return.line"]
            .sudo()
            .search([("return_id", "in", self.ids)])
        )

    def _create_lines(self, result, collected, typed):
        section = False
        unverified = set(result.unverified)
        vals = []
        headers = {}
        filled = set()
        sequence = 0
        for code, entry in result.entries.items():
            casillero = entry.casillero
            previous = section
            section = self._section_of(self.form, code, section)
            sequence += 1
            if section and section != previous:
                # The title of the section, as printed on the form.
                headers[section] = len(vals)
                vals.append(
                    {
                        "return_id": self.id,
                        "sequence": sequence,
                        "section": section,
                        "display_type": SECTION_ROW,
                    }
                )
                sequence += 1
            shown = bool(entry.typed_in) or has_value(code, float(entry.value))
            if shown:
                filled.add(section)
            vals.append(
                {
                    "return_id": self.id,
                    "sequence": sequence,
                    "section": section,
                    "code": code,
                    "concept": casillero.concept or False,
                    "label": casillero.label,
                    "kind": casillero.kind.value,
                    "value": float(entry.value),
                    "typed_in": entry.typed_in,
                    "unverified": code in unverified,
                    "shown": shown,
                    "move_line_ids": [(6, 0, sorted(aml_ids(entry.contributions)))],
                }
            )
        for key, index in headers.items():
            vals[index]["shown"] = key in filled
        self.env["l10n_ec.sri.tax.return.line"].sudo().create(vals)

    def _create_codes(self, result, collected):
        refs = {}
        for line in collected.lines:
            if line.code and line.move_ref.startswith("aml:"):
                refs.setdefault(line.code, set()).add(int(line.move_ref[4:]))
        vals = [
            {
                "return_id": self.id,
                "code": code,
                "casillero": totals.casillero,
                "base": float(totals.base),
                "withheld": float(totals.withheld),
                "move_line_ids": [(6, 0, sorted(refs.get(code, ())))],
            }
            for code, totals in sorted(result.by_code.items())
        ]
        self.env["l10n_ec.sri.tax.return.code"].sudo().create(vals)

    def _recompute_values(self):
        """Totals again after a manual value changed (lines are not read again)."""
        for ret in self:
            __, result = ret._result()
            for line in ret.line_ids:
                entry = result.entries.get(line.code)
                if entry is None:
                    continue
                line.with_context(tax_return_internal=True).sudo().write(
                    {
                        "value": float(entry.value),
                        "typed_in": entry.typed_in,
                        "unverified": line.code in result.unverified,
                    }
                )
            ret._refresh_shown()

    def _refresh_shown(self):
        """Which rows the default list holds: the casilleros with a value and their titles."""
        for ret in self:
            rows = ret._all_lines()
            filled = set()
            for line in rows.filtered(lambda row: not row.display_type):
                shown = line.typed_in or has_value(line.code, line.value)
                if shown:
                    filled.add(line.section)
                if shown != line.shown:
                    line.with_context(tax_return_internal=True).write({"shown": shown})
            for header in rows.filtered("display_type"):
                shown = header.section in filled
                if shown != header.shown:
                    header.with_context(tax_return_internal=True).write(
                        {"shown": shown}
                    )

    def action_show_all_lines(self):
        self._check_manager()
        self.write({"show_all_lines": True})
        return True

    def action_show_filled_lines(self):
        self._check_manager()
        self.write({"show_all_lines": False})
        return True

    # --- ATS cross-check -------------------------------------------------------------

    def action_cross_check(self):
        for ret in self:
            ret._check_manager()
            if ret.state != "computed":
                raise UserError(self.env._("Calculate the form first."))
            ret.sudo()._run_cross_check(ret._result()[1])
        return True

    def _run_cross_check(self, result):
        self.ensure_one()
        self.discrepancy_ids.sudo().unlink()
        company = self.company_id.with_company(self.company_id)
        values = {
            "crosschecked_on": fields.Datetime.now(),
            "crosscheck_message": False,
        }
        found = []
        try:
            ats, __ = AtsCollector(company, int(self.year), int(self.month)).collect()
        except (UserError, AtsError) as exc:
            values.update(crosscheck_state="error", crosscheck_message=str(exc))
        else:
            form_104 = result if self.form == "104" else None
            form_103 = result if self.form == "103" else None
            found = cross_check(form_104, form_103, ats)
            values["crosscheck_state"] = "differences" if found else "ok"
        self.write(values)
        self.env["l10n_ec.sri.tax.return.discrepancy"].sudo().create(
            [
                {
                    "return_id": self.id,
                    "kind": item.kind.value,
                    "form": item.form,
                    "casilleros": ", ".join(item.casilleros),
                    "form_value": float(item.form_value),
                    "ats_value": float(item.ats_value),
                    "difference": float(item.difference),
                    "detail": item.detail or False,
                }
                for item in found
            ]
        )

    # --- reports ---------------------------------------------------------------------

    def _report_sections(self):
        """Casilleros with a value or typed in, grouped in sections, for the exports."""
        self.ensure_one()
        sections = []
        labels = dict(self.line_ids._fields["section"]._description_selection(self.env))
        for line in self.line_ids.sorted("sequence"):
            if not (line.value or line.typed_in or line.unverified):
                continue
            if not sections or sections[-1]["key"] != line.section:
                sections.append(
                    {"key": line.section, "title": labels[line.section], "rows": []}
                )
            sections[-1]["rows"].append(line)
        return sections

    def action_print_pdf(self):
        self._check_manager()
        if self.filtered(lambda ret: ret.state != "computed"):
            raise UserError(self.env._("Calculate the form first."))
        return self.env.ref("l10n_ec_sri.action_report_tax_return").report_action(self)

    def action_export_xlsx(self):
        self.ensure_one()
        self._check_manager()
        if self.state != "computed":
            raise UserError(self.env._("Calculate the form first."))
        from ..tools.tax_forms_xlsx import build_workbook

        self.env["ir.attachment"].search(
            [("res_model", "=", self._name), ("res_id", "=", self.id)]
        ).filtered(lambda a: a.name.endswith(".xlsx")).unlink()
        attachment = self.env["ir.attachment"].create(
            {
                "name": "SRI-%s-%s-%s.xlsx" % (self.form, self.year, self.month),
                "raw": build_workbook(self),
                "mimetype": "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }


class SriTaxReturnLine(models.Model):
    """One casillero of a tax return."""

    _name = "l10n_ec.sri.tax.return.line"
    _description = "SRI Tax Form Casillero"
    _order = "return_id, sequence, id"

    return_id = fields.Many2one(
        "l10n_ec.sri.tax.return", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="return_id.company_id", store=True, index=True, readonly=True
    )
    sequence = fields.Integer()
    section = fields.Selection(SECTIONS)
    display_type = fields.Selection(
        [(SECTION_ROW, "Section")],
        default=False,
        help="A section row holds the title of the casilleros that follow.",
    )
    shown = fields.Boolean(
        help="Listed by default: the casillero has a value (or one typed in), or the "
        "section row has such a casillero."
    )
    code = fields.Char(string="Casillero")
    concept = fields.Char(
        string="Concept No.", help="Number in the SRI XML/JSON guide."
    )
    label = fields.Char(string="Description")
    display_label = fields.Char(string="Row title", compute="_compute_display_label")
    kind = fields.Selection(KINDS)
    value = fields.Float(string="Manual input", digits=(16, 4))
    value_text = fields.Char(string="Value", compute="_compute_value_text")
    typed_in = fields.Boolean(
        string="Typed in",
        help="A value typed by the accountant. Untick to use the default again.",
    )
    unverified = fields.Boolean(
        string="To verify",
        help="A total whose formula is inferred from the layout of the form: no SRI "
        "document states it. Check it against the SRI portal before filing.",
    )
    move_line_ids = fields.Many2many(
        "account.move.line",
        "l10n_ec_sri_tax_return_line_aml_rel",
        "line_id",
        "move_line_id",
        string="Journal Items",
    )
    move_line_count = fields.Integer(compute="_compute_move_line_count")

    @api.depends("value", "code", "display_type")
    def _compute_value_text(self):
        for line in self:
            digits = 4 if line.code in RATIO_CASILLEROS else 2
            line.value_text = (
                False
                if line.display_type
                else formatLang(self.env, line.value, digits=digits)
            )

    @api.depends("display_type", "section", "label")
    def _compute_display_label(self):
        titles = dict(self._fields["section"]._description_selection(self.env))
        for line in self:
            line.display_label = (
                titles.get(line.section, "") if line.display_type else line.label
            )

    @api.depends("move_line_ids")
    def _compute_move_line_count(self):
        for line in self:
            line.move_line_count = len(line.move_line_ids)

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get("tax_return_internal"):
            return super().write(vals)
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(
                self.env._("Only accounting managers can edit the forms.")
            )
        if set(vals) - EDITABLE:
            raise UserError(
                self.env._("Only the manual casilleros of a form can be edited.")
            )
        if self.filtered("display_type"):
            raise UserError(self.env._("A section title cannot be edited."))
        computed = self.filtered(lambda line: line.kind != Kind.MANUAL.value)
        if computed:
            raise UserError(
                self.env._(
                    "Casillero %s is computed from the books: it cannot be edited.",
                    computed[0].code,
                )
            )
        if "value" in vals and "typed_in" not in vals:
            vals = dict(vals, typed_in=True)
        result = super().write(vals)
        self.return_id._recompute_values()
        return result

    def action_drill_down(self):
        self.ensure_one()
        if not self.move_line_ids:
            raise UserError(
                self.env._("No journal item fed the casillero %s.", self.code)
            )
        return _journal_items_action(
            self.env._("Casillero %(code)s", code=self.code), self.move_line_ids
        )


class SriTaxReturnCode(models.Model):
    """Base and withheld amount of one SRI retention code (form 103)."""

    _name = "l10n_ec.sri.tax.return.code"
    _description = "SRI Tax Form Retention Code"
    _order = "return_id, code"

    return_id = fields.Many2one(
        "l10n_ec.sri.tax.return", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="return_id.company_id", store=True, index=True, readonly=True
    )
    code = fields.Char(string="Retention Code", required=True)
    casillero = fields.Char()
    base = fields.Float(digits=(16, 2))
    withheld = fields.Float(digits=(16, 2))
    move_line_ids = fields.Many2many(
        "account.move.line",
        "l10n_ec_sri_tax_return_code_aml_rel",
        "code_id",
        "move_line_id",
        string="Journal Items",
    )

    def action_drill_down(self):
        self.ensure_one()
        if not self.move_line_ids:
            raise UserError(
                self.env._("No journal item fed the retention code %s.", self.code)
            )
        return _journal_items_action(
            self.env._("Retention code %(code)s", code=self.code), self.move_line_ids
        )


class SriTaxReturnDiscrepancy(models.Model):
    """A difference between the form and the ATS of the same month."""

    _name = "l10n_ec.sri.tax.return.discrepancy"
    _description = "SRI Tax Form vs ATS Discrepancy"
    _order = "return_id, id"

    return_id = fields.Many2one(
        "l10n_ec.sri.tax.return", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="return_id.company_id", store=True, index=True, readonly=True
    )
    kind = fields.Selection(DISCREPANCY_KINDS, string="Concept", required=True)
    form = fields.Char()
    casilleros = fields.Char()
    form_value = fields.Float(string="Form", digits=(16, 2))
    ats_value = fields.Float(string="ATS", digits=(16, 2))
    difference = fields.Float(digits=(16, 2))
    detail = fields.Char()
    kind_label = fields.Char(compute="_compute_kind_label")

    @api.depends("kind")
    def _compute_kind_label(self):
        labels = dict(self._fields["kind"]._description_selection(self.env))
        for item in self:
            item.kind_label = labels.get(item.kind, item.kind)


def _journal_items_action(name, lines):
    return {
        "type": "ir.actions.act_window",
        "name": name,
        "res_model": "account.move.line",
        "view_mode": "list,form",
        "domain": [("id", "in", lines.ids)],
        "context": {"create": False},
    }
