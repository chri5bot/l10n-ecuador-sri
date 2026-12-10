"""S4: access keys from the text of the SRI "comprobantes recibidos" report."""

from datetime import date

from sri_ec.access_key import build_access_key
from sri_ec.received import access_keys_from_text

K1 = "1210202601179001234500110010020000000111234567818"
K2 = "1210202601179001234500110010020000000121234567813"
K3 = build_access_key(
    date(2026, 10, 1), "01", "1790012345001", "2", "001", "001", 7, "11112222"
)


def test_returns_unique_keys_in_order_of_first_appearance():
    text = f"{K2}\n{K1}\n{K2}\n{K3}\n{K1}"
    assert access_keys_from_text(text) == [K2, K1, K3]


def test_is_format_agnostic_about_columns_and_separators():
    tsv = f"1\t001-002-000000011\t{K1}\tAUTORIZADO\n2\t001-002-000000012\t{K2}\n"
    csv = f'"{K1}","FACTURA";{K2}|'
    assert access_keys_from_text(tsv) == [K1, K2]
    assert access_keys_from_text(csv) == [K1, K2]


def test_skips_runs_with_an_invalid_check_digit():
    bad = K1[:-1] + str((int(K1[-1]) + 1) % 10)
    assert access_keys_from_text(f"{bad} {K2}") == [K2]


def test_only_exact_49_digit_runs_count():
    assert access_keys_from_text(K1[:-1]) == []  # 48 digits
    assert access_keys_from_text(K1 + "5") == []  # 50 digits
    assert access_keys_from_text(f"{K1}x{K2}") == [K1, K2]
    assert access_keys_from_text(f"n.{K1}.") == [K1]


def test_empty_and_keyless_text():
    assert access_keys_from_text("") == []
    assert access_keys_from_text("RUC 1790012345001 total 112.00") == []


def test_accepts_bytes_from_a_download():
    assert access_keys_from_text(f"x {K1}\r\n".encode()) == [K1]
