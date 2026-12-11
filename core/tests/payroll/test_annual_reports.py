"""SRI annual employment reports: Formulario 107 figures and the RDEP annex."""

from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from sri_ec.payroll.annual_reports import (
    AnnualMonthAmounts,
    EmployeeAnnualInput,
    EmployerAnnualReport,
    PersonalExpenseBreakdown,
    build_rdep_xml,
    summarize_employee,
    summarize_employer,
)
from sri_ec.payroll.parameters import PayrollParameters, TaxBracket
from sri_ec.xsd.validate import validate_rdep

D = Decimal


def _brackets_2026() -> tuple[TaxBracket, ...]:
    return (
        TaxBracket(D("0"), D("12208"), D("0"), D("0")),
        TaxBracket(D("12208"), D("15549"), D("0"), D("0.05")),
        TaxBracket(D("15549"), D("20188"), D("167"), D("0.10")),
        TaxBracket(D("20188"), D("26700"), D("631"), D("0.12")),
        TaxBracket(D("26700"), D("35136"), D("1412"), D("0.15")),
        TaxBracket(D("35136"), D("46575"), D("2678"), D("0.20")),
        TaxBracket(D("46575"), D("62005"), D("4965"), D("0.25")),
        TaxBracket(D("62005"), D("82679"), D("8823"), D("0.30")),
        TaxBracket(D("82679"), D("109956"), D("15025"), D("0.35")),
        TaxBracket(D("109956"), None, D("24572"), D("0.37")),
    )


def _params() -> PayrollParameters:
    return PayrollParameters(
        year=2026,
        sbu=D("482"),
        iess_personal_rate=D("0.0945"),
        iess_employer_rate=D("0.1115"),
        iece_rate=D("0.005"),
        secap_rate=D("0.005"),
        reserve_fund_rate=D("0.0833"),
        income_tax_brackets=_brackets_2026(),
        personal_expense_max_ratio_or_amounts={
            "rebate_rate": D("0.18"),
            "basic_family_basket": D("821.80"),
        },
        personal_expense_dependent_multipliers=((0, D("7")), (5, D("20"))),
        personal_expense_catastrophic_multiplier=D("100"),
        sources={},
        to_verify=True,
    )


def _employee(**overrides) -> EmployeeAnnualInput:
    defaults = {
        "identification_type": "C",
        "identification": "1700000019",
        "last_names": "LOPEZ",
        "first_names": "ANA",
        "months": (),
        "parameters": _params(),
        "personal_expenses": PersonalExpenseBreakdown(),
    }
    defaults.update(overrides)
    return EmployeeAnnualInput(**defaults)


def _full_year() -> EmployeeAnnualInput:
    """Twelve months at 2,000 of IESS base. Tax is worked out in the test."""
    quiet = AnnualMonthAmounts(iess_base=D("2000.00"), personal_iess=D("189.00"))
    closing = AnnualMonthAmounts(
        iess_base=D("2000.00"),
        personal_iess=D("189.00"),
        thirteenth=D("2000.00"),
        fourteenth=D("482.00"),
        reserve_fund=D("1999.20"),
        profit_sharing=D("500.00"),
        income_tax_withheld=D("696.28"),
    )
    return _employee(
        months=(quiet,) * 11 + (closing,),
        personal_expenses=PersonalExpenseBreakdown(housing=D("1000.00")),
    )


class TestFullYearWithholding:
    def test_income_tax_and_components_add_up(self):
        summary = summarize_employee(_full_year())
        assert summary.suel_sal == D("24000.00")
        assert summary.personal_iess == D("2268.00")
        assert summary.thirteenth == D("2000.00")
        assert summary.fourteenth == D("482.00")
        assert summary.reserve_fund == D("1999.20")
        assert summary.profit_sharing == D("500.00")
        assert summary.income_tax_withheld == D("696.28")
        assert summary.months_reported == 12
        # 349 = 301 + 305. Décimos and the reserve fund stay out of it.
        assert summary.taxable_with_this_employer == D("24500.00")
        # 399 = 301 + 305 - 351. Personal expenses are not subtracted.
        assert summary.taxable_base == D("22232.00")
        # Bracket 20,188–26,700: 631 + (22,232 - 20,188) * 12% = 876.28.
        assert summary.income_tax_caused == D("876.28")
        # min(821.80 * 7, 1,000) * 0.18 = 180.00.
        assert summary.personal_expense_rebate == D("180.00")
        assert summary.tax_after_rebate == D("696.28")
        assert summary.personal_expenses.housing == D("1000.00")
        assert summary.personal_expenses.total == D("1000.00")


class TestPartialYear:
    def test_only_months_with_payslips_are_summed(self):
        month = AnnualMonthAmounts(
            iess_base=D("800.00"),
            personal_iess=D("75.60"),
        )
        closing = AnnualMonthAmounts(
            iess_base=D("800.00"),
            personal_iess=D("75.60"),
            thirteenth=D("100.00"),
        )
        summary = summarize_employee(
            _employee(
                identification="1760999920",
                last_names="PEREZ",
                first_names="LUIS",
                months=(month,) * 3 + (closing,),
            )
        )
        assert summary.months_reported == 4
        assert summary.suel_sal == D("3200.00")
        assert summary.personal_iess == D("302.40")
        assert summary.thirteenth == D("100.00")
        assert summary.fourteenth == D("0.00")
        assert summary.taxable_base == D("2897.60")
        assert summary.income_tax_caused == D("0.00")
        assert summary.income_tax_withheld == D("0.00")


class TestZeroWithholding:
    def test_income_under_the_exempt_bracket_withholds_nothing(self):
        month = AnnualMonthAmounts(iess_base=D("400.00"), personal_iess=D("37.80"))
        summary = summarize_employee(
            _employee(
                identification="1760999920",
                last_names="PEREZ",
                first_names="LUIS",
                months=(month,) * 12,
            )
        )
        assert summary.suel_sal == D("4800.00")
        assert summary.personal_iess == D("453.60")
        assert summary.taxable_base == D("4346.40")
        assert summary.income_tax_caused == D("0.00")
        assert summary.personal_expense_rebate == D("0.00")
        assert summary.tax_after_rebate == D("0.00")
        assert summary.income_tax_withheld == D("0.00")


class TestRdepXml:
    def test_official_example_validates_against_the_bundled_xsd(self):
        example = Path(__file__).parents[3] / "docs/research/rdep/Ejemplo_XML_2023.xml"
        if not example.exists():
            pytest.skip("official RDEP example not shipped in this repository")
        validate_rdep(example.read_bytes())

    def test_built_annex_validates_and_employer_totals_add_up(self):
        report = summarize_employer(
            ruc="1700000019001",
            year=2026,
            employees=(_full_year(), _partial_for_xml()),
        )
        assert isinstance(report, EmployerAnnualReport)
        assert report.withholding_total == D("696.28")
        assert report.withholding_total == sum(
            (employee.income_tax_withheld for employee in report.employees), D("0")
        )
        xml = build_rdep_xml(report)
        validate_rdep(xml)
        root = etree.fromstring(xml)
        assert root.tag == "rdep"
        assert root.findtext("numRuc") == "1700000019001"
        assert root.findtext("anio") == "2026"
        assert root.findtext("tipoEmpleador") == "PRIVADO_MIXTO"
        assert root.findtext("enteSegSocial") == "IESS"
        assert root.find("contribucion") is None
        rows = root.findall("retRelDep/datRetRelDep")
        assert len(rows) == 2
        first, second = rows
        assert first.findtext("empleado/idRet") == "1700000019"
        assert first.findtext("empleado/apellidoTrab") == "LOPEZ"
        assert first.findtext("empleado/nombreTrab") == "ANA"
        assert first.findtext("empleado/tipIdDiscap") == "N"
        assert first.findtext("empleado/idDiscap") == "999"
        assert first.findtext("empleado/tipoTrabajDiscap") == "01"
        assert first.findtext("suelSal") == "24000.00"
        assert first.findtext("decimTer") == "2000.00"
        assert first.findtext("partUtil") == "500.00"
        assert first.findtext("apoPerIess") == "2268.00"
        assert first.findtext("deducVivienda") == "1000.00"
        assert first.findtext("deduccionTurismo") == "0.00"
        assert first.findtext("basImp") == "22232.00"
        assert first.findtext("impRentCaus") == "876.28"
        assert first.findtext("rebajaGastosPersonales") == "180.00"
        assert first.findtext("valRet") == "696.28"
        assert first.find("contribucion") is None
        assert second.findtext("empleado/idRet") == "1760999920"
        assert second.findtext("valRet") == "0.00"
        assert second.findtext("suelSal") == "4800.00"


def _partial_for_xml() -> EmployeeAnnualInput:
    month = AnnualMonthAmounts(iess_base=D("400.00"), personal_iess=D("37.80"))
    return _employee(
        identification="1760999920",
        last_names="PEREZ",
        first_names="LUIS",
        months=(month,) * 12,
    )


class TestRejectedInput:
    def test_galapagos_rebate_is_not_implemented_without_ipceg(self):
        with pytest.raises(ValueError, match="Galapagos"):
            summarize_employee(_employee(galapagos_benefit=True, months=()))
