"""IESS employer batch novelty files (Procesos Batch).

Official field layout and examples (the examples are reproduced with the
repository test RUC and cedula in place of the third-party IDs):
https://hl5.iess.gob.ec/emp/PrjEmpNovBatJSPhtml/ksempm1320b.html
Code tables (partial):
https://hl5.iess.gob.ec/emp/PrjEmpNovBatJSPhtml/ksempm1320c.html
"""

from decimal import Decimal

import pytest

from sri_ec.payroll.iess_files import (
    IessEntRow,
    IessInsRow,
    IessMsuRow,
    IessPaymentOrigin,
    IessSalaryVariationCause,
    IessSalRow,
    IessSocialInsuranceCode,
    IessWorkExitCause,
    IessWorkScheduleCode,
    write_ent_file,
    write_ins_file,
    write_msu_file,
    write_sal_file,
)


def test_ent_row_matches_official_example():
    # ksempm1320b.html section 1 (Aviso de entrada)
    row = IessEntRow(
        company_ruc="1700000019001",
        branch_code="0001",
        year=2003,
        month=3,
        employee_id="1700000019",
        hire_date="19950101",
        registration_date="20030101",
        work_schedule=IessWorkScheduleCode.NORMAL,
        social_insurance=IessSocialInsuranceCode.LEY_21,
        employer_type_code="2",
        work_relation_code="06",
        job_title="Cargo",
        sector_code="1608551004148",
        salary=Decimal("111.11"),
        payment_origin=IessPaymentOrigin.OWN_FUNDS,
    )
    assert write_ent_file([row]) == (
        b"1700000019001;0001;2003;03;ENT;1700000019;19950101;20030101;"
        b"1;R;2;06;Cargo;1608551004148;111.11;P\n"
    )


def test_sal_row_matches_official_example():
    row = IessSalRow(
        company_ruc="1700000019001",
        branch_code="0001",
        year=2003,
        month=3,
        employee_id="1700000019",
        exit_date="20030131",
        cause=IessWorkExitCause.VOLUNTARY_ABANDONMENT,
        death_date="00000000",
    )
    assert write_sal_file([row]) == (
        b"1700000019001;0001;2003;03;SAL;1700000019;20030131;A;00000000\n"
    )


def test_msu_row_matches_official_example():
    row = IessMsuRow(
        company_ruc="1700000019001",
        branch_code="0001",
        year=2003,
        month=3,
        employee_id="1700000019",
        new_salary=Decimal("222.22"),
    )
    assert write_msu_file([row]) == (
        b"1700000019001;0001;2003;03;MSU;1700000019;222.22\n"
    )


def test_ins_row_matches_official_example():
    # Official example uses cause "X"; annex ksempm1320c lists only "O" (otros).
    row = IessInsRow(
        company_ruc="1700000019001",
        branch_code="0001",
        year=2003,
        month=3,
        employee_id="1700000019",
        extra_amount=Decimal("12.34"),
        cause=IessSalaryVariationCause.OTHER,
    )
    assert write_ins_file([row]) == (
        b"1700000019001;0001;2003;03;INS;1700000019;12.34;O\n"
    )


def test_rejects_invalid_cedula_length():
    with pytest.raises(ValueError, match="employee_id"):
        IessMsuRow(
            company_ruc="1700000019001",
            branch_code="0001",
            year=2026,
            month=3,
            employee_id="123",
            new_salary=Decimal("500.00"),
        )


def test_rejects_invalid_ruc():
    with pytest.raises(ValueError, match="company_ruc"):
        IessMsuRow(
            company_ruc="1700000019",
            branch_code="0001",
            year=2026,
            month=3,
            employee_id="1760999920",
            new_salary=Decimal("500.00"),
        )
