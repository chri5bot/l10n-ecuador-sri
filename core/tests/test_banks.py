from datetime import date
from decimal import Decimal

import pytest

from sri_ec.banks import (
    BANK_CODES,
    BankPaymentError,
    PaymentFileRequest,
    PaymentLine,
    payment_file_name,
    write_payment_file,
)


def line(**kw):
    base = dict(
        name="Pérez Ñandú",
        id_type="C",
        id_number="0102030405",
        account_type="AHO",
        account_number="2200123456",
        bank_code="32",
        amount=Decimal("123.90"),
        reference="Fact. 001-001/123",
    )
    base.update(kw)
    return PaymentLine(**base)


def req(bank, *lines):
    return PaymentFileRequest(bank=bank, lines=tuple(lines), date=date(2026, 11, 7))


def fields(bank="internacional", **kw):
    out = write_payment_file(req(bank, line(**kw))).decode("ascii")
    return out.split("\t")


def errors(bank="internacional", *lines):
    with pytest.raises(BankPaymentError) as exc:
        write_payment_file(req(bank, *lines))
    return exc.value.errors


GOLDEN_LINES = (
    line(),
    line(
        name="Muñoz & Hnos.",
        id_type="R",
        id_number="0990000000001",
        account_type="CTE",
        account_number="0012345678",
        amount=Decimal("5.00"),
        reference="Pago/abril-2026",
    ),
)


@pytest.mark.parametrize(
    "bank,code",
    [("pichincha", "10"), ("internacional", "32"), ("bgr", "42")],
)
def test_golden_file_per_bank(bank, code):
    lines = tuple(
        PaymentLine(**{**ln.__dict__, "bank_code": code}) for ln in GOLDEN_LINES
    )
    expected = (
        f"PA\t1\tUSD\t12390\tCTA\tAHO\t2200123456\tFACT 001001123\tC\t0102030405"
        f"\tPEREZ NANDU\t{code}\r\n"
        f"PA\t2\tUSD\t500\tCTA\tCTE\t0012345678\tPAGOABRIL2026\tR\t0990000000001"
        f"\tMUNOZ & HNOS\t{code}"
    )
    assert write_payment_file(req(bank, *lines)) == expected.encode("ascii")


def test_fields_order_and_fixed_values():
    f = fields()
    assert len(f) == 12
    assert (f[0], f[2], f[4]) == ("PA", "USD", "CTA")


def test_contrapartida_is_line_number_from_one():
    out = write_payment_file(req("internacional", line(), line(), line()))
    assert [ln.split("\t")[1] for ln in out.decode().split("\r\n")] == ["1", "2", "3"]


def test_value_in_cents_without_separators():
    assert fields(amount=Decimal("123.90"))[3] == "12390"
    assert fields(amount=Decimal("0.05"))[3] == "5"
    assert fields(amount=Decimal("7"))[3] == "700"


def test_lines_crlf_no_header_no_trailing_newline_and_ascii():
    out = write_payment_file(req("bgr", line(bank_code="42"), line(bank_code="42")))
    assert out.count(b"\r\n") == 1 and not out.endswith(b"\r\n")
    assert out.startswith(b"PA\t")
    out.decode("ascii")


def test_normalisation_rules():
    f = fields(name="  ñandú-ÁÉ.  x/y\t z ", reference="a - b . c / d")
    assert f[10] == "NANDUAE XY Z"
    assert f[7] == "A B C D"


def test_leading_zeros_kept():
    f = fields(id_number="0000123456", account_number="000987")
    assert f[9] == "0000123456" and f[6] == "000987"


def test_reference_and_name_are_truncated():
    f = fields(reference="R" * 60, name="N" * 60)
    assert len(f[7]) == 40 and len(f[10]) == 41


def test_error_beyond_max_length_for_other_fields():
    assert errors("internacional", line(account_number="1" * 21))
    assert errors("internacional", line(id_number="1" * 15))


def test_amount_must_be_positive_with_two_decimals():
    for bad in ("0", "-1.00", "1.234"):
        (e,) = errors("internacional", line(amount=Decimal(bad)))
        assert e.field == "amount" and e.line == 1


def test_value_over_13_digits():
    (e,) = errors("internacional", line(amount=Decimal("100000000000.00")))
    assert e.field == "amount"


def test_account_and_id_must_be_digits():
    e = errors("internacional", line(account_number="22A0", id_number="01 02"))
    assert {x.field for x in e} == {"account_number", "id_number"}


def test_unknown_id_type():
    (e,) = errors("internacional", line(id_type="X"))
    assert e.field == "id_type"


def test_bank_code_required_except_pichincha_blank():
    (e,) = errors("internacional", line(bank_code=""))
    assert e.field == "bank_code"
    (e,) = errors("bgr", line(bank_code=""))
    assert e.field == "bank_code"
    assert fields("pichincha", bank_code="")[11] == ""


def test_bank_code_too_long_per_profile():
    (e,) = errors("bgr", line(bank_code="1234"))
    assert e.field == "bank_code"
    assert fields("pichincha", bank_code="1" * 13)[11] == "1" * 13
    (e,) = errors("internacional", line(bank_code="1" * 14))
    assert e.field == "bank_code"


def test_every_offending_line_is_listed():
    e = errors(
        "internacional",
        line(),
        line(amount=Decimal("0")),
        line(id_type="X", account_number="ab"),
    )
    assert [(x.line, x.field) for x in e] == [
        (2, "amount"),
        (3, "account_number"),
        (3, "id_type"),
    ]
    assert all(x.reason for x in e)


def test_profiles_differ_only_in_bank_code_rules():
    same = line(bank_code="10")
    a = write_payment_file(req("pichincha", same))
    b = write_payment_file(req("internacional", same))
    c = write_payment_file(req("bgr", same))
    assert a == b == c


def test_bank_codes_table():
    assert {k: v.code for k, v in BANK_CODES.items()} == {
        "pichincha": "10",
        "guayaquil": "17",
        "pacifico": "30",
        "internacional": "32",
        "produbanco": "36",
        "bolivariano": "37",
        "bgr": "42",
    }


def test_file_name():
    assert payment_file_name("bgr", date(2026, 11, 7), 3) == "PAGOS_BGR_20261107_03.txt"


def test_non_ascii_left_after_normalisation_is_dropped():
    out = fields(name="O’Brien «Ltda»", reference="Pago nº 5 – €")
    assert out[10] == "OBRIEN LTDA"
    assert out[7] == "PAGO NO 5"


def test_empty_name_is_an_error():
    found = errors("internacional", line(name=" .-/ "))
    assert [(e.line, e.field) for e in found] == [(1, "name")]


def test_unknown_issuing_bank_is_refused():
    with pytest.raises(ValueError, match="unsupported bank 'guayaquil'"):
        write_payment_file(req("guayaquil", line()))


def test_passport_may_be_alphanumeric_but_cedula_and_ruc_stay_digits():
    assert fields(id_type="P", id_number="ab-1234567")[9] == "AB1234567"
    found = errors("internacional", line(id_type="C", id_number="AB12345678"))
    assert [(e.line, e.field) for e in found] == [(1, "id_number")]


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_non_finite_amount_is_a_line_error(amount):
    found = errors("internacional", line(amount=Decimal(amount)), line())
    assert [(e.line, e.field) for e in found] == [(1, "amount")]


def test_every_error_carries_a_stable_code_and_limit():
    found = errors(
        "bgr",
        line(account_number="12A", bank_code="1234", amount=Decimal("0")),
        line(id_type="P", id_number="AB-12345678901234", name="", bank_code=""),
    )
    assert {(e.line, e.field, e.code, e.limit) for e in found} == {
        (1, "account_number", "not_digits", None),
        (1, "bank_code", "bank_code_invalid", 3),
        (1, "amount", "amount_invalid", None),
        (2, "id_number", "passport_invalid", 14),
        (2, "name", "name_empty", None),
        (2, "bank_code", "bank_code_missing", None),
    }
