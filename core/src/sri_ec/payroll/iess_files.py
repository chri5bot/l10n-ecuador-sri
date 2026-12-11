"""IESS employer batch novelty files (flat ASCII upload).

Layouts and examples: https://hl5.iess.gob.ec/emp/PrjEmpNovBatJSPhtml/ksempm1320b.html
Partial code tables: https://hl5.iess.gob.ec/emp/PrjEmpNovBatJSPhtml/ksempm1320c.html

Line endings are not specified by IESS; this module uses ASCII LF (``\\n``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum


class IessWorkScheduleCode(str, Enum):
    NORMAL = "1"


class IessSocialInsuranceCode(str, Enum):
    LEY_21 = "R"
    MIXED = "M"


class IessPaymentOrigin(str, Enum):
    OWN_FUNDS = "P"
    STATE_BUDGET = "E"


class IessWorkExitCause(str, Enum):
    CONTRACT_END = "T"
    VOLUNTARY_RESIGNATION = "V"
    MUTUAL_AGREEMENT = "B"
    UNILATERAL_DISMISSAL = "R"
    POSITION_SUPPRESSION = "S"
    POSITION_REMOVAL = "D"
    PERMANENT_DISABILITY = "I"
    DEATH = "F"
    VOLUNTARY_ABANDONMENT = "A"


class IessSalaryVariationCause(str, Enum):
    OTHER = "O"


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _format_money(value: Decimal) -> str:
    q = _quantize_money(value)
    text = f"{q:.2f}"
    if len(text) > 14:
        raise ValueError(f"amount exceeds 14 characters: {text!r}")
    return text


def _validate_ruc(ruc: str) -> str:
    if len(ruc) != 13 or not ruc.isdigit():
        raise ValueError(f"company_ruc must be 13 digits: {ruc!r}")
    return ruc


def _validate_branch(branch: str) -> str:
    if len(branch) != 4 or not branch.isdigit():
        raise ValueError(f"branch_code must be 4 digits: {branch!r}")
    return branch


def _validate_cedula(cedula: str) -> str:
    if len(cedula) != 10 or not cedula.isdigit():
        raise ValueError(f"employee_id must be 10 digits: {cedula!r}")
    return cedula


def _validate_period(year: int, month: int) -> tuple[int, int]:
    if year < 1900 or year > 9999:
        raise ValueError(f"year out of range: {year}")
    if month < 1 or month > 12:
        raise ValueError(f"month out of range: {month}")
    return year, month


def _validate_yyyymmdd(value: str, field: str) -> str:
    if len(value) != 8 or not value.isdigit():
        raise ValueError(f"{field} must be YYYYMMDD: {value!r}")
    return value


def _encode_lines(lines: Iterable[str]) -> bytes:
    return "".join(f"{line}\n" for line in lines).encode("ascii")


@dataclass(frozen=True)
class IessEntRow:
    company_ruc: str
    branch_code: str
    year: int
    month: int
    employee_id: str
    hire_date: str
    registration_date: str
    work_schedule: IessWorkScheduleCode
    social_insurance: IessSocialInsuranceCode
    employer_type_code: str
    work_relation_code: str
    job_title: str
    sector_code: str
    salary: Decimal
    payment_origin: IessPaymentOrigin

    def __post_init__(self) -> None:
        object.__setattr__(self, "company_ruc", _validate_ruc(self.company_ruc))
        object.__setattr__(self, "branch_code", _validate_branch(self.branch_code))
        _validate_period(self.year, self.month)
        object.__setattr__(self, "employee_id", _validate_cedula(self.employee_id))
        _validate_yyyymmdd(self.hire_date, "hire_date")
        _validate_yyyymmdd(self.registration_date, "registration_date")
        if len(self.employer_type_code) != 1 or not self.employer_type_code.isdigit():
            raise ValueError(
                f"employer_type_code must be 1 digit: {self.employer_type_code!r}"
            )
        if len(self.work_relation_code) != 2 or not self.work_relation_code.isdigit():
            raise ValueError(
                f"work_relation_code must be 2 digits: {self.work_relation_code!r}"
            )
        if not self.job_title or len(self.job_title) > 64:
            raise ValueError("job_title must be 1 to 64 characters")
        if ";" in self.job_title:
            raise ValueError("job_title must not contain ';'")
        if len(self.sector_code) != 13 or not self.sector_code.isdigit():
            raise ValueError(f"sector_code must be 13 digits: {self.sector_code!r}")

    def to_line(self) -> str:
        return ";".join(
            [
                self.company_ruc,
                self.branch_code,
                f"{self.year:04d}",
                f"{self.month:02d}",
                "ENT",
                self.employee_id,
                self.hire_date,
                self.registration_date,
                self.work_schedule.value,
                self.social_insurance.value,
                self.employer_type_code,
                self.work_relation_code,
                self.job_title,
                self.sector_code,
                _format_money(self.salary),
                self.payment_origin.value,
            ]
        )


@dataclass(frozen=True)
class IessSalRow:
    company_ruc: str
    branch_code: str
    year: int
    month: int
    employee_id: str
    exit_date: str
    cause: IessWorkExitCause
    death_date: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "company_ruc", _validate_ruc(self.company_ruc))
        object.__setattr__(self, "branch_code", _validate_branch(self.branch_code))
        _validate_period(self.year, self.month)
        object.__setattr__(self, "employee_id", _validate_cedula(self.employee_id))
        _validate_yyyymmdd(self.exit_date, "exit_date")
        _validate_yyyymmdd(self.death_date, "death_date")

    def to_line(self) -> str:
        return ";".join(
            [
                self.company_ruc,
                self.branch_code,
                f"{self.year:04d}",
                f"{self.month:02d}",
                "SAL",
                self.employee_id,
                self.exit_date,
                self.cause.value,
                self.death_date,
            ]
        )


@dataclass(frozen=True)
class IessMsuRow:
    company_ruc: str
    branch_code: str
    year: int
    month: int
    employee_id: str
    new_salary: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "company_ruc", _validate_ruc(self.company_ruc))
        object.__setattr__(self, "branch_code", _validate_branch(self.branch_code))
        _validate_period(self.year, self.month)
        object.__setattr__(self, "employee_id", _validate_cedula(self.employee_id))

    def to_line(self) -> str:
        return ";".join(
            [
                self.company_ruc,
                self.branch_code,
                f"{self.year:04d}",
                f"{self.month:02d}",
                "MSU",
                self.employee_id,
                _format_money(self.new_salary),
            ]
        )


@dataclass(frozen=True)
class IessInsRow:
    company_ruc: str
    branch_code: str
    year: int
    month: int
    employee_id: str
    extra_amount: Decimal
    cause: IessSalaryVariationCause

    def __post_init__(self) -> None:
        object.__setattr__(self, "company_ruc", _validate_ruc(self.company_ruc))
        object.__setattr__(self, "branch_code", _validate_branch(self.branch_code))
        _validate_period(self.year, self.month)
        object.__setattr__(self, "employee_id", _validate_cedula(self.employee_id))

    def to_line(self) -> str:
        return ";".join(
            [
                self.company_ruc,
                self.branch_code,
                f"{self.year:04d}",
                f"{self.month:02d}",
                "INS",
                self.employee_id,
                _format_money(self.extra_amount),
                self.cause.value,
            ]
        )


def write_ent_file(rows: Sequence[IessEntRow]) -> bytes:
    return _encode_lines(row.to_line() for row in rows)


def write_sal_file(rows: Sequence[IessSalRow]) -> bytes:
    return _encode_lines(row.to_line() for row in rows)


def write_msu_file(rows: Sequence[IessMsuRow]) -> bytes:
    return _encode_lines(row.to_line() for row in rows)


def write_ins_file(rows: Sequence[IessInsRow]) -> bytes:
    return _encode_lines(row.to_line() for row in rows)
