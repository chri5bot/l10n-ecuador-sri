import re
from datetime import date
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from sri_ec.supercias.plan import Statement, account, is_leaf, parent_of
from sri_ec.supercias.statements import (
    CURRENT_GAIN,
    CURRENT_LOSS,
    PRIOR_GAIN,
    PRIOR_LOSS,
    ZERO,
    AccountBalance,
    ResultEntry,
    Row,
    StatementResult,
    accumulate_earlier_results,
    compute_eri,
    compute_esf,
    render_txt,
)

REPORTS = [
    ("esf", "Statement of financial position (ESF)"),
    ("eri", "Statement of comprehensive income (ERI)"),
]
STATEMENT_OF = {"esf": Statement.ESF, "eri": Statement.ERI}
WARNING_KINDS = [
    ("unmapped", "Account without Supercias code"),
    ("unknown_code", "Code not in the statement"),
    ("not_leaf", "Code is a total"),
    ("sign", "Unexpected sign"),
    ("cuadre", "Assets differ from liabilities plus equity"),
    ("oci", "Comprehensive income booked in equity"),
    ("closing", "Year-end closing entry"),
]
BALANCE_GROUPS = ["asset", "liability", "equity"]
RESULT_GROUPS = ["income", "expense"]
RESULT_CODES = (CURRENT_GAIN, CURRENT_LOSS, PRIOR_GAIN, PRIOR_LOSS)


def _level(statement, code):
    level = 0
    parent = parent_of(statement, code)
    while parent:
        level += 1
        parent = parent_of(statement, parent)
    return level


class SuperciasStatement(models.Model):
    """The ESF and ERI one company files with the Supercias for one year.

    The adapter only reads the posted balances; ``sri_ec.supercias`` maps them to the
    2023 plan, rolls them up, checks them and renders the TXT files. The rows are
    stored so they can be reviewed, drilled down and downloaded as computed.
    """

    _name = "l10n_ec.supercias.statement"
    _description = "Supercias Financial Statements"
    _order = "year desc, company_id"

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
        domain="[('partner_id.country_id.code', '=', 'EC')]",
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    # Text, not a number: the web client groups the digits of an integer (2.025 / 2,025).
    year = fields.Char(
        required=True,
        default=lambda self: str(fields.Date.context_today(self).year - 1),
    )
    state = fields.Selection(
        [("draft", "Draft"), ("computed", "Computed")],
        default="draft",
        readonly=True,
        copy=False,
    )
    computed_on = fields.Datetime(string="Computed on", readonly=True, copy=False)
    cuadre_difference = fields.Monetary(
        string="Cuadre difference",
        readonly=True,
        copy=False,
        help="Assets minus liabilities minus equity. It must be zero.",
    )
    line_ids = fields.One2many(
        "l10n_ec.supercias.statement.line", "statement_id", string="Rows", copy=False
    )
    esf_line_ids = fields.One2many(
        "l10n_ec.supercias.statement.line",
        "statement_id",
        string="ESF rows",
        domain=[("report", "=", "esf")],
    )
    eri_line_ids = fields.One2many(
        "l10n_ec.supercias.statement.line",
        "statement_id",
        string="ERI rows",
        domain=[("report", "=", "eri")],
    )
    warning_ids = fields.One2many(
        "l10n_ec.supercias.statement.warning",
        "statement_id",
        string="Warnings",
        copy=False,
    )
    warning_count = fields.Integer(compute="_compute_warning_count")
    unverified_codes = fields.Char(
        string="Unverified totals", compute="_compute_unverified_codes"
    )

    _company_year_unique = models.Constraint(
        "UNIQUE(company_id, year)",
        "There are already Supercias statements for that company and year.",
    )

    @api.depends("year", "company_id")
    def _compute_name(self):
        for statement in self:
            statement.name = "Supercias %s" % (statement.year or "")

    @api.depends("warning_ids")
    def _compute_warning_count(self):
        for statement in self:
            statement.warning_count = len(statement.warning_ids)

    @api.depends("line_ids.inferred", "line_ids.value")
    def _compute_unverified_codes(self):
        """The inferred ERI totals that carry a value: a zero one has nothing to check."""
        for statement in self:
            currency = statement.currency_id
            lines = statement.line_ids.filtered(
                lambda line, currency=currency: (
                    line.inferred and not currency.is_zero(line.value)
                )
            )
            codes = lines.sorted("sequence").mapped("code")
            statement.unverified_codes = ", ".join(codes) or False

    @api.constrains("year")
    def _check_year(self):
        for statement in self:
            year = statement.year or ""
            if not re.fullmatch(r"[0-9]{4}", year) or int(year) < 2000:
                raise ValidationError(self.env._("The year must have four digits."))

    def write(self, vals):
        if {"company_id", "year"} & set(vals):
            computed = self.filtered(lambda statement: statement.state == "computed")
            # Another company or year is another statement: the old rows no longer apply.
            computed.line_ids.unlink()
            computed.warning_ids.unlink()
            self._txt_attachments().unlink()
            if computed:
                vals = dict(vals, state="draft", computed_on=False, cuadre_difference=0)
        return super().write(vals)

    # --- reading the books -----------------------------------------------------------

    def _period(self):
        year = int(self.year)
        return date(year, 1, 1), date(year, 12, 31)

    def _grouped_balances(self, groups, domain):
        """Posted balance per account of ``groups``: [(account, Decimal)]."""
        company = self.company_id
        lines = self.env["account.move.line"].with_company(company)
        rows = lines._read_group(
            [
                ("company_id", "=", company.id),
                ("parent_state", "=", "posted"),
                ("account_id.internal_group", "in", groups),
                *domain,
            ],
            ["account_id"],
            ["balance:sum"],
        )
        currency = company.currency_id
        return [
            (account_rec.with_company(company), Decimal(str(currency.round(total))))
            for account_rec, total in rows
        ]

    @staticmethod
    def _account_balances(grouped):
        return [
            AccountBalance(
                account_rec.code,
                account_rec._l10n_ec_supercias_effective_code(),
                balance,
                name=account_rec.name,
                ref=str(account_rec.id),
            )
            for account_rec, balance in grouped
        ]

    def _results_by_year(self, end):
        """Unclosed income minus expenses per calendar year up to ``end``."""
        company = self.company_id
        lines = self.env["account.move.line"].with_company(company)
        rows = lines._read_group(
            [
                ("company_id", "=", company.id),
                ("parent_state", "=", "posted"),
                ("account_id.internal_group", "in", RESULT_GROUPS),
                ("date", "<=", end),
            ],
            ["date:year"],
            ["balance:sum"],
        )
        currency = company.currency_id
        return {
            period.year: -Decimal(str(currency.round(total)))
            for period, total in rows
            if period
        }

    def _result_entries(self, end, accounts):
        """Posted entries on the period result ``accounts`` up to ``end``, by date. The
        amount offset by income and expense lines in the move is marked ``closing``."""
        if not accounts:
            return []
        company = self.company_id
        currency = company.currency_id
        move_lines = self.env["account.move.line"].with_company(company)
        lines = move_lines.search(
            [
                ("company_id", "=", company.id),
                ("parent_state", "=", "posted"),
                ("account_id", "in", [acc.id for acc in accounts]),
                ("date", "<=", end),
            ]
        )
        totals = {}
        dates = {}
        for line in lines:
            balance = Decimal(str(currency.round(line.balance)))
            if not balance:
                continue
            # A reversal belongs with the entry it undoes, on that entry's side.
            origin, depth = line.move_id, 0
            while origin.reversed_entry_id:
                origin, depth = origin.reversed_entry_id, depth + 1
            side = (balance < 0) if depth % 2 else (balance > 0)
            key = (origin, line.account_id, side)
            totals[key] = totals.get(key, Decimal(0)) + balance
            dates.setdefault(
                origin.id, origin.date if origin.date <= end else line.move_id.date
            )
        nonzero = [(key, total) for key, total in totals.items() if total]
        origin_ids = list({origin.id for (origin, _acc, _side), _total in nonzero})
        closed_left = {}
        if origin_ids:
            closed_left = {
                move.id: -Decimal(str(currency.round(total)))
                for move, total in move_lines._read_group(
                    [
                        ("move_id", "in", origin_ids),
                        ("account_id.internal_group", "in", RESULT_GROUPS),
                    ],
                    ["move_id"],
                    ["balance:sum"],
                )
            }
        nonzero.sort(key=lambda item: (dates[item[0][0].id], item[0][0].id))
        result = []
        for (origin, account_rec, _side), total in nonzero:
            entry_year = dates[origin.id].year
            ref = str(account_rec.id)
            left = closed_left.get(origin.id, ZERO)
            closing = sorted((ZERO, left, total))[1]
            if closing:
                closed_left[origin.id] = left - closing
                result.append(ResultEntry(ref, entry_year, closing, closing=True))
            rest = total - closing
            if rest:
                result.append(ResultEntry(ref, entry_year, rest))
        return result

    def _closing_entries(self, start, end):
        """The posted entries of the period that close income and expenses into the
        results accounts: ``(closing, mixed)``. ``mixed`` also book other accounts, so
        their closing part cannot be told apart."""
        company = self.company_id
        period = [("date", ">=", start), ("date", "<=", end)]
        results = self.env["account.account"].union(
            *(
                account_rec
                for account_rec, _balance in self._grouped_balances(
                    BALANCE_GROUPS, period
                )
                if account_rec._l10n_ec_supercias_effective_code() in RESULT_CODES
            )
        )
        closing = mixed = moves = self.env["account.move"].with_company(company)
        for move in moves.search(
            [
                ("company_id", "=", company.id),
                ("state", "=", "posted"),
                *period,
                ("line_ids.account_id", "in", results.ids),
                ("line_ids.account_id.internal_group", "in", RESULT_GROUPS),
            ],
            order="date, id",
        ):
            lines = move.line_ids.filtered("balance")
            booked = lines.filtered(lambda line: line.account_id in results)
            unclosed = lines.filtered(
                lambda line: line.account_id.internal_group in RESULT_GROUPS
            )
            result = sum(unclosed.mapped("balance"))
            if booked and lines == booked | unclosed:
                closing |= move
            elif any(line.balance * result < 0 for line in booked):
                mixed |= move
        return closing, mixed

    def _compute_results(self):
        """The core ESF and ERI of the year."""
        self.ensure_one()
        start, end = self._period()
        year = int(self.year)
        year_domain = [("date", ">=", start), ("date", "<=", end)]
        balance_sheet = self._grouped_balances(BALANCE_GROUPS, [("date", "<=", end)])
        closing, mixed = self._closing_entries(start, end)
        of_the_year = self._grouped_balances(
            RESULT_GROUPS, [*year_domain, ("move_id", "not in", closing.ids)]
        )
        equity_of_the_year = self._grouped_balances(["equity"], year_domain)
        results = self._results_by_year(end)
        current_result = results.get(year, Decimal(0))
        prior_result = sum(
            (amount for y, amount in results.items() if y < year), Decimal(0)
        )
        result_accounts = [
            account_rec
            for account_rec, _balance in balance_sheet
            if account_rec._l10n_ec_supercias_effective_code()
            in (CURRENT_GAIN, CURRENT_LOSS)
        ]
        entries = self._result_entries(end, result_accounts)
        esf = compute_esf(
            year,
            accumulate_earlier_results(
                year,
                self._account_balances(balance_sheet),
                results,
                entries,
            ),
            current_result=current_result,
            prior_result=prior_result,
        )
        eri = compute_eri(
            year,
            self._account_balances(of_the_year),
            self._account_balances(equity_of_the_year),
            closing=closing.mapped("name"),
            mixed=mixed.mapped("name"),
        )
        return esf, eri

    # --- actions ---------------------------------------------------------------------

    def action_compute(self):
        """Read the books of the year and store the rows and the warnings."""
        for statement in self:
            statement._compute()
        return True

    def _compute(self):
        self.ensure_one()
        esf, eri = self._compute_results()
        self.line_ids.unlink()
        self.warning_ids.unlink()
        line_values, warning_values = [], []
        for report, result in (("esf", esf), ("eri", eri)):
            statement = STATEMENT_OF[report]
            for sequence, row in enumerate(result.rows, start=1):
                line_values.append(
                    {
                        "statement_id": self.id,
                        "report": report,
                        "sequence": sequence,
                        "code": row.code,
                        "name": row.account.name,
                        "level": _level(statement, row.code),
                        "value": float(row.value),
                        "is_total": not is_leaf(statement, row.code),
                        "inferred": row.code in result.inferred,
                        "account_ids": [
                            fields.Command.set(
                                sorted({int(src.ref) for src in row.sources})
                            )
                        ],
                    }
                )
            for warning in result.warnings:
                warning_values.append(
                    {
                        "statement_id": self.id,
                        "report": report,
                        "kind": warning.kind,
                        "message": warning.message,
                        "code": warning.code or False,
                        "account_id": int(warning.ref)
                        if warning.ref.isdigit()
                        else False,
                    }
                )
        self.env["l10n_ec.supercias.statement.line"].create(line_values)
        self.env["l10n_ec.supercias.statement.warning"].create(warning_values)
        self.write(
            {
                "state": "computed",
                "computed_on": fields.Datetime.now(),
                "cuadre_difference": float(esf.cuadre_difference or 0),
            }
        )

    def _stored_result(self, report):
        """The stored rows of one statement as a core result, to render as reviewed."""
        self.ensure_one()
        statement = STATEMENT_OF[report]
        lines = self.line_ids.filtered(lambda line: line.report == report)
        rows = tuple(
            Row(account(statement, line.code), Decimal(str(line.value)))
            for line in lines.sorted("sequence")
        )
        return StatementResult(statement, int(self.year), rows, ())

    def _txt_attachments(self):
        return self.env["ir.attachment"].search(
            [
                ("res_model", "=", self._name),
                ("res_id", "in", self.ids),
                ("name", "=like", "Supercias-%.txt"),
            ]
        )

    def _download(self, report):
        self.ensure_one()
        if self.state != "computed":
            self._compute()
        name = "Supercias-%s-%s.txt" % (report.upper(), self.year)
        self.env["ir.attachment"].search(
            [
                ("res_model", "=", self._name),
                ("res_id", "=", self.id),
                ("name", "=", name),
            ]
        ).unlink()
        attachment = self.env["ir.attachment"].create(
            {
                "name": name,
                "raw": render_txt(self._stored_result(report)).encode("utf-8"),
                "mimetype": "text/plain",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }

    def action_download_esf(self):
        return self._download("esf")

    def action_download_eri(self):
        return self._download("eri")


class SuperciasStatementLine(models.Model):
    """One row of the ESF or the ERI, in plan order."""

    _name = "l10n_ec.supercias.statement.line"
    _description = "Supercias Statement Row"
    _order = "statement_id, report, sequence, id"

    statement_id = fields.Many2one(
        "l10n_ec.supercias.statement",
        string="Supercias statements",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="statement_id.company_id", store=True, index=True
    )
    currency_id = fields.Many2one(related="statement_id.currency_id")
    report = fields.Selection(REPORTS, string="Statement", required=True)
    sequence = fields.Integer()
    code = fields.Char(required=True)
    name = fields.Char(string="Account", required=True)
    indented_name = fields.Char(string="Description", compute="_compute_indented_name")
    level = fields.Integer()
    value = fields.Monetary()
    is_total = fields.Boolean(string="Total")
    inferred = fields.Boolean(
        string="Unverified",
        help="Its formula is inferred from the labels of the plan: no Supercias "
        "document states it.",
    )
    account_ids = fields.Many2many("account.account", string="Accounts")
    account_count = fields.Integer(compute="_compute_account_count")

    @api.depends("name", "level")
    def _compute_indented_name(self):
        for line in self:
            line.indented_name = " " * (line.level or 0) + (line.name or "")

    @api.depends("account_ids")
    def _compute_account_count(self):
        for line in self:
            line.account_count = len(line.account_ids)

    def action_drill_down(self):
        """The posted journal items behind this row, for the period of its statement."""
        self.ensure_one()
        start, end = self.statement_id._period()
        domain = [
            ("company_id", "=", self.company_id.id),
            ("parent_state", "=", "posted"),
            ("account_id", "in", self.account_ids.ids),
            ("date", "<=", end),
        ]
        if self.report == "eri":
            closing, _mixed = self.statement_id._closing_entries(start, end)
            domain += [("date", ">=", start), ("move_id", "not in", closing.ids)]
        return {
            "type": "ir.actions.act_window",
            "name": "%s %s" % (self.code, self.name),
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "domain": domain,
            "context": {"search_default_group_by_account": 1, "create": False},
        }


class SuperciasStatementWarning(models.Model):
    """A check of the computed statements. It warns, it never blocks the download."""

    _name = "l10n_ec.supercias.statement.warning"
    _description = "Supercias Statement Warning"
    _order = "statement_id, id"

    statement_id = fields.Many2one(
        "l10n_ec.supercias.statement",
        string="Supercias statements",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="statement_id.company_id", store=True, index=True
    )
    report = fields.Selection(REPORTS, string="Statement")
    kind = fields.Selection(WARNING_KINDS, string="Check", required=True)
    message = fields.Char(required=True)
    code = fields.Char()
    account_id = fields.Many2one("account.account", string="Account")
