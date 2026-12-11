from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..tools.parameters import (
    brackets_to_core,
    parameter_to_core,
)

DEFER_BRACKET_CONTIGUITY_CTX = "l10n_ec_payroll_defer_bracket_contiguity_validation"

_SEED_2027_XMLID = "l10n_ec_payroll.payroll_parameter_2027"
_SEED_2027_BASIC_BASKET = 821.80
_SEED_2027_MULTIPLIERS = (
    (0, 7.0),
    (1, 9.0),
    (2, 11.0),
    (3, 14.0),
    (4, 17.0),
    (5, 20.0),
)
_SEED_2027_BRACKETS = (
    (0.0, 12208.0, 0.0, 0.0),
    (12208.0, 15549.0, 0.0, 0.05),
    (15549.0, 20188.0, 167.0, 0.10),
    (20188.0, 26700.0, 631.0, 0.12),
    (26700.0, 35136.0, 1412.0, 0.15),
    (35136.0, 46575.0, 2678.0, 0.20),
    (46575.0, 62005.0, 4965.0, 0.25),
    (62005.0, 82679.0, 8823.0, 0.30),
    (82679.0, 109956.0, 15025.0, 0.35),
    (109956.0, False, 24572.0, 0.37),
)


class L10nEcPayrollParameter(models.Model):
    _name = "l10n_ec.payroll.parameter"
    _description = "Ecuador payroll legal parameters by year"
    _order = "year desc, company_id"
    _rec_name = "year"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    year = fields.Integer(required=True, index=True)
    sbu = fields.Float(
        string="SBU (USD/month)",
        digits=(16, 2),
        help="Salario Básico Unificado for the year.",
    )
    iess_personal_rate = fields.Float(
        string="IESS personal rate",
        digits=(16, 6),
    )
    iess_employer_rate = fields.Float(
        string="IESS employer rate",
        digits=(16, 6),
    )
    iece_rate = fields.Float(string="IECE rate", digits=(16, 6))
    secap_rate = fields.Float(string="SECAP rate", digits=(16, 6))
    reserve_fund_rate = fields.Float(
        string="Reserve fund rate",
        digits=(16, 6),
        help="Fondos de reserva (monthly provision rate).",
    )
    personal_expense_rebate_rate = fields.Float(
        string="Personal expense rebate rate",
        digits=(16, 6),
    )
    personal_expense_basic_basket = fields.Float(
        string="Basic family basket (USD)",
        digits=(16, 2),
    )
    personal_expense_max_0_dependents = fields.Float(
        string="Max personal expenses (0 dependents, USD/year)",
        digits=(16, 2),
    )
    personal_expense_catastrophic_multiplier = fields.Float(
        string="Catastrophic illness basket multiplier",
        digits=(16, 2),
        default=100.0,
        help="Multiplier for canasta básica when catastrophic/rare/orphan disease applies.",
    )
    dependent_multiplier_ids = fields.One2many(
        "l10n_ec.payroll.dependent.multiplier",
        "parameter_id",
        string="Dependents multipliers",
        copy=True,
    )
    bracket_ids = fields.One2many(
        "l10n_ec.payroll.tax.bracket",
        "parameter_id",
        string="Income tax brackets",
        copy=True,
    )
    to_verify = fields.Boolean(
        string="To verify against official source",
        default=True,
    )
    to_verify_reason = fields.Text(
        string="Why to verify",
        translate=True,
        help="Which values are unconfirmed or provisional, and why.",
    )
    income_tax_provisional = fields.Boolean(
        string="Provisional income-tax table",
        help="The table is a carry-over from the previous year until the SRI publishes it.",
    )
    basic_basket_provisional = fields.Boolean(
        string="Provisional basic family basket",
        help="The January basket is a carry-over until INEC publishes it.",
    )
    source_url_sbu = fields.Char(string="SBU source URL")
    source_url_iess = fields.Char(string="IESS rates source URL")
    source_url_income_tax = fields.Char(string="Income tax source URL")
    source_url_personal_expense = fields.Char(
        string="Personal expense limits source URL",
    )
    source_url_reserve_fund = fields.Char(string="Reserve fund source URL")
    # Décimo accrual boundaries and payment deadlines (arts. 111 and 113 Código del Trabajo).
    thirteenth_accrual_start_month = fields.Integer(default=12)
    thirteenth_accrual_start_day = fields.Integer(default=1)
    thirteenth_accrual_end_month = fields.Integer(default=11)
    thirteenth_accrual_end_day = fields.Integer(default=30)
    thirteenth_payment_month = fields.Integer(default=12)
    thirteenth_payment_day = fields.Integer(
        default=24,
        help="Commonly 24 December; confirm against official sources.",
    )
    fourteenth_sierra_accrual_start_month = fields.Integer(default=8)
    fourteenth_sierra_accrual_start_day = fields.Integer(default=1)
    fourteenth_sierra_accrual_end_month = fields.Integer(default=7)
    fourteenth_sierra_accrual_end_day = fields.Integer(default=31)
    fourteenth_sierra_payment_month = fields.Integer(default=8)
    fourteenth_sierra_payment_day = fields.Integer(default=15)
    fourteenth_costa_accrual_start_month = fields.Integer(default=3)
    fourteenth_costa_accrual_start_day = fields.Integer(default=1)
    fourteenth_costa_accrual_end_month = fields.Integer(default=2)
    fourteenth_costa_accrual_end_day = fields.Integer(
        default=28,
        help="End of February (29 in leap years when day is 28).",
    )
    fourteenth_costa_payment_month = fields.Integer(default=3)
    fourteenth_costa_payment_day = fields.Integer(default=15)
    source_url_decimo = fields.Char(
        string="Décimo tercero/cuarto source URL",
        help="Legal reference (e.g. Código del Trabajo arts. 111 and 113).",
    )
    # Settlement (liquidación de haberes) — arts. 69, 71, 185, 188 Código del Trabajo.
    settlement_desahucio_rate = fields.Float(
        string="Desahucio bonus rate",
        digits=(16, 6),
        default=0.25,
        help=(
            "Art. 185: 25% of last monthly wage per completed year of service, also when "
            "the worker resigns (art. 184). To verify: unpaid year fractions."
        ),
    )
    settlement_dismissal_flat_years = fields.Integer(
        string="Dismissal flat indemnity (max years)",
        default=3,
        help="Art. 188: up to this many service years, pay flat months.",
    )
    settlement_dismissal_flat_months = fields.Integer(
        string="Dismissal flat indemnity (months)",
        default=3,
    )
    settlement_dismissal_max_months = fields.Integer(
        string="Dismissal indemnity cap (months)",
        default=25,
        help="Art. 188: maximum months of remuneration.",
    )
    settlement_vacation_base_days = fields.Integer(
        string="Vacation base days per year",
        default=15,
        help="Art. 69.",
    )
    settlement_vacation_seniority_from_year = fields.Integer(
        string="Extra vacation day from service year",
        default=6,
        help="Art. 69: one extra day per year after the fifth year.",
    )
    settlement_vacation_seniority_extra_cap = fields.Integer(
        string="Cap on seniority vacation extra days",
        default=15,
        help="Art. 69: additional days by seniority shall not exceed fifteen.",
    )
    settlement_vacation_remuneration_divisor = fields.Integer(
        string="Vacation pay divisor",
        default=24,
        help="Art. 71: one twenty-fourth of annual remuneration.",
    )
    settlement_vacation_days_per_period = fields.Integer(
        string="Vacation days per pay period",
        default=15,
        help="Days in the base vacation block for art. 71 liquidation (to_verify).",
    )
    source_url_settlement = fields.Char(
        string="Settlement source URL",
        default="https://www.presidencia.gob.ec/wp-content/uploads/2024/05/CODIGO_DEL_TRABAJO_2024.pdf",
    )
    # Profit sharing (utilidades) — arts. 97, 105 CT; MDT-2020-079.
    profit_sharing_cap_sbu_multiplier = fields.Float(
        string="Profit sharing cap (× SBU)",
        digits=(16, 2),
        default=0.0,
        help=(
            "0 = no cap. Art. 97.1 CT (24 x SBU, excess to IESS) was declared "
            "unconstitutional by Corte Constitucional Sentencia 002-18-SIN-CC "
            "(21 March 2018), so the cap is off by default."
        ),
    )
    profit_sharing_payment_month = fields.Integer(
        default=4,
        help="Payment year is fiscal_year + 1 (commonly April; art. 105 CT).",
    )
    profit_sharing_payment_day = fields.Integer(
        default=15,
        help="Commonly 15 April of the year after the fiscal year (to_verify).",
    )
    profit_sharing_redistribute_five_when_no_loads = fields.Boolean(
        string="Redistribute 5% by days when no cargas",
        default=True,
        help=(
            "When no worker has accredited family loads, split the 5% pool "
            "like the 10% pool (MDT-2017 art. 7; derogated — to_verify)."
        ),
    )
    source_url_profit_sharing = fields.Char(
        string="Profit sharing source URL",
        default="https://www.gob.ec/sites/default/files/regulations/2020-06/ACUERDO-MINISTERIAL-2020-079-UTILIDADES.pdf",
    )

    _year_company_unique = models.Constraint(
        "UNIQUE(year, company_id)",
        "Payroll parameters must be unique per year and company.",
    )

    def to_core(self):
        """Map this record to :class:`sri_ec.payroll.parameters.PayrollParameters`."""
        self.ensure_one()
        return parameter_to_core(self)

    @api.model
    def _seed_2027_reason(self, sbu, income_tax, basket, lang="en_US"):
        """Verification note covering only the seeded values that apply."""
        env = self.with_context(lang=lang).env
        sentences = (
            (
                sbu,
                env._(
                    "SBU USD 500 comes from Decreto Ejecutivo 538 (2026-11-23), read in the press "
                    "and a law-firm note; the official text and the Ministry of Labour agreement "
                    "it orders were not yet published on 2026-11-26."
                ),
            ),
            (
                income_tax,
                env._(
                    "The income-tax table is the 2026 table (NAC-DGERCGC25-00000043), PROVISIONAL: "
                    "the SRI had not published the 2027 table on 2026-11-26 (it published 2026's "
                    "on 2025-12-29)."
                ),
            ),
            (
                basket,
                env._(
                    "The basic family basket is January 2026's (USD 821.80), PROVISIONAL: INEC "
                    "publishes January 2027's in February 2027 (RALRTI art. 104 allows the last "
                    "known value, adjusted later)."
                ),
            ),
            (
                True,
                env._(
                    "Income-tax withholding starts in February 2027 (none on January pay, "
                    "RALRTI art. 104), so these provisional values first affect February; when "
                    "the SRI and INEC publish the official figures, update this record and "
                    "reliquidate the withholdings."
                ),
            ),
        )
        return "\n".join(text for applies, text in sentences if applies)

    @api.model
    def _es_ec_installed(self):
        return any(
            code == "es_EC" for code, _name in self.env["res.lang"].get_installed()
        )

    @api.model
    def _seed_2027_parameters(self):
        """Seed 2027 parameters for the main company without overwriting an existing row."""
        seeded = self.env.ref(_SEED_2027_XMLID, raise_if_not_found=False)
        if seeded:
            # es_EC may have been activated after the seed ran: backfill its note.
            if self._es_ec_installed():
                parts = (
                    seeded.sbu == 500.0,
                    seeded.income_tax_provisional,
                    seeded.basic_basket_provisional,
                )
                en = seeded.with_context(lang="en_US").to_verify_reason
                es = seeded.with_context(lang="es_EC").to_verify_reason
                if en == self._seed_2027_reason(*parts) and (not es or es == en):
                    seeded.update_field_translations(
                        "to_verify_reason",
                        {"es_EC": self._seed_2027_reason(*parts, lang="es_EC")},
                    )
            return
        company = self.env.ref("base.main_company", raise_if_not_found=False)
        if not company:
            return
        record = self.search(
            [("year", "=", 2027), ("company_id", "=", company.id)],
            limit=1,
        )
        reason_parts = None
        if not record:
            record = self.with_context(lang="en_US").create(
                {
                    "year": 2027,
                    "company_id": company.id,
                    "to_verify": True,
                    "income_tax_provisional": True,
                    "basic_basket_provisional": True,
                    "to_verify_reason": self._seed_2027_reason(True, True, True),
                    "sbu": 500.0,
                    "iess_personal_rate": 0.0945,
                    "iess_employer_rate": 0.1115,
                    "iece_rate": 0.005,
                    "secap_rate": 0.005,
                    "reserve_fund_rate": 0.0833,
                    "personal_expense_rebate_rate": 0.18,
                    "personal_expense_basic_basket": _SEED_2027_BASIC_BASKET,
                    "personal_expense_max_0_dependents": 5752.60,
                    "personal_expense_catastrophic_multiplier": 100.0,
                    "dependent_multiplier_ids": [
                        Command.create({"dependents": deps, "multiplier": mult})
                        for deps, mult in _SEED_2027_MULTIPLIERS
                    ],
                    "source_url_sbu": (
                        "https://tzvs.ec/2026/11/25/"
                        "decreto-ejecutivo-538-nuevo-salario-basico-de-usd-500-para-2027/"
                    ),
                    "source_url_iess": (
                        "https://www.iess.gob.ec/documents/10162/33703/C.D.+501"
                    ),
                    "source_url_income_tax": (
                        "https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/"
                        "descargar?id=bb7aac3c-251d-4243-9477-10a3ba8e7355"
                        "&nombre=NAC-DGERCGC25-00000043.pdf"
                    ),
                    "source_url_personal_expense": (
                        "https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/"
                        "descargar/e6837384-9873-40b6-a927-6518b81635ac/"
                        "BOLETI%CC%81N%20032%20-%20%20JUNIO%2C%20MES%20PARA%20ACTUALIZAR"
                        "%20LA%20PROYECCI%CC%93N%20DE%20GASTOS%20PERSONALES%202026.pdf"
                    ),
                    "source_url_reserve_fund": (
                        "https://www.gob.ec/regulaciones/"
                        "reglamento-pago-devolucion-fondos-reserva"
                    ),
                    "source_url_decimo": (
                        "https://www.trabajo.gob.ec/wp-content/uploads/downloads/"
                        "2013/07/CODIGO-DEL-TRABAJO.pdf"
                    ),
                    "thirteenth_payment_day": 24,
                    "profit_sharing_cap_sbu_multiplier": 0,
                    "profit_sharing_payment_month": 4,
                    "profit_sharing_payment_day": 15,
                    "profit_sharing_redistribute_five_when_no_loads": True,
                    "source_url_profit_sharing": (
                        "https://www.gob.ec/sites/default/files/regulations/2020-06/"
                        "ACUERDO-MINISTERIAL-2020-079-UTILIDADES.pdf"
                    ),
                    "bracket_ids": [
                        Command.create(
                            {
                                "lower": lower,
                                "upper": upper,
                                "base_tax": base_tax,
                                "rate": rate,
                            }
                        )
                        for lower, upper, base_tax, rate in _SEED_2027_BRACKETS
                    ],
                }
            )
            reason_parts = (True, True, True)
        else:
            vals = {}
            if (
                tuple(
                    (b.lower, b.upper or False, b.base_tax, b.rate)
                    for b in record.bracket_ids.sorted("lower")
                )
                == _SEED_2027_BRACKETS
            ):
                vals["income_tax_provisional"] = True
            if record.personal_expense_basic_basket == _SEED_2027_BASIC_BASKET:
                vals["basic_basket_provisional"] = True
            if vals:
                vals["to_verify"] = True
                if not record.to_verify_reason:
                    reason_parts = (
                        record.sbu == 500.0,
                        vals.get("income_tax_provisional", False),
                        vals.get("basic_basket_provisional", False),
                    )
                    vals["to_verify_reason"] = self._seed_2027_reason(*reason_parts)
                record.with_context(lang="en_US").write(vals)
        if reason_parts and self._es_ec_installed():
            record.update_field_translations(
                "to_verify_reason",
                {"es_EC": self._seed_2027_reason(*reason_parts, lang="es_EC")},
            )
        self.env["ir.model.data"]._update_xmlids(
            [{"xml_id": _SEED_2027_XMLID, "record": record, "noupdate": True}]
        )

    @api.model
    def get_for_year(self, year, company):
        """Return the parameter record for ``year`` and ``company``."""
        company_id = company.id if hasattr(company, "id") else company
        param = self.search(
            [("year", "=", year), ("company_id", "=", company_id)],
            limit=1,
        )
        if not param:
            raise UserError(
                self.env._(
                    "No Ecuador payroll parameters are configured for year %(year)s "
                    "and company %(company)s.",
                    year=year,
                    company=company.display_name
                    if hasattr(company, "display_name")
                    else company,
                )
            )
        return param

    def _validate_income_tax_brackets_core(self):
        self.ensure_one()
        brackets = self.bracket_ids.sorted("lower")
        if not brackets:
            raise ValidationError(
                self.env._("At least one income tax bracket is required.")
            )
        try:
            brackets_to_core(brackets)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def _check_brackets_after_save(self):
        self.env.flush_all()
        for param in self:
            if param.bracket_ids:
                param._validate_income_tax_brackets_core()

    def _with_deferred_bracket_contiguity_validation(self):
        return self.with_context(**{DEFER_BRACKET_CONTIGUITY_CTX: True})

    def _without_deferred_bracket_contiguity_validation(self):
        ctx = dict(self.env.context)
        ctx.pop(DEFER_BRACKET_CONTIGUITY_CTX, None)
        return self.with_env(self.env(context=ctx))

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get("bracket_ids") for vals in vals_list):
            records = super(
                L10nEcPayrollParameter,
                self._with_deferred_bracket_contiguity_validation(),
            ).create(vals_list)
        else:
            records = super().create(vals_list)
        records.env.flush_all()
        records._without_deferred_bracket_contiguity_validation()._check_brackets_after_save()
        return records._without_deferred_bracket_contiguity_validation()

    def write(self, vals):
        bracket_commands = "bracket_ids" in vals
        if bracket_commands:
            res = super(
                L10nEcPayrollParameter,
                self._with_deferred_bracket_contiguity_validation(),
            ).write(vals)
            self._without_deferred_bracket_contiguity_validation()._check_brackets_after_save()
        else:
            res = super().write(vals)
        return res

    @api.constrains(
        "iess_personal_rate",
        "iess_employer_rate",
        "iece_rate",
        "secap_rate",
        "reserve_fund_rate",
        "personal_expense_rebate_rate",
    )
    def _check_rates(self):
        for param in self:
            for field_name in (
                "iess_personal_rate",
                "iess_employer_rate",
                "iece_rate",
                "secap_rate",
                "reserve_fund_rate",
                "personal_expense_rebate_rate",
            ):
                value = param[field_name]
                if value < 0 or value > 1:
                    raise ValidationError(
                        self.env._(
                            "%(field)s must be between 0 and 1.", field=field_name
                        )
                    )
