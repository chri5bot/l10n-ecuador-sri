from decimal import Decimal as D

import pytest

from sri_ec.taxmap import TaxMappingError, resolve_tax


@pytest.mark.parametrize(
    ("group", "code"),
    [
        ("zero_vat", "0"),
        ("vat12", "2"),
        ("vat14", "3"),
        ("vat15", "4"),
        ("vat05", "5"),
        ("not_charged_vat", "6"),
        ("exempt_vat", "7"),
        ("vat08", "8"),
        ("vat13", "10"),
    ],
)
def test_iva_code_comes_from_the_tax_group_type(group, code):
    resolved = resolve_tax(group, D("15"), name="IVA")
    assert (resolved.code, resolved.percentage_code) == ("2", code)


def test_iva_rate_comes_from_the_tariff_table():
    assert resolve_tax("vat15", D("15")).rate == D("15")
    assert resolve_tax("not_charged_vat", D("0")).rate == D("0")


def test_diferenciado_uses_the_tax_amount_as_rate():
    resolved = resolve_tax("vat08", D("8"))
    assert (resolved.percentage_code, resolved.rate) == ("8", D("8"))


def test_diferenciado_with_a_fixed_amount_tax_has_zero_rate():
    assert resolve_tax("vat08", D("3"), amount_type="fixed").rate == D("0")


def test_percentage_override_replaces_the_group_code():
    resolved = resolve_tax("zero_vat", D("0"), percentage_override="7")
    assert resolved.percentage_code == "7"
    assert resolved.rate == D("0")


def test_override_is_stripped_and_validated():
    assert (
        resolve_tax("vat15", D("15"), percentage_override=" 2 ").percentage_code == "2"
    )
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("vat15", D("15"), percentage_override="99", name="IVA X")
    assert "IVA X" in str(exc.value)
    assert "99" in str(exc.value)


def test_ice_requires_its_own_code():
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("ice", D("10"), name="ICE cola")
    assert "ICE cola" in str(exc.value)
    assert "l10n_ec_sri_ice_code" in str(exc.value)


def test_ice_ignores_the_iva_override_field():
    with pytest.raises(TaxMappingError):
        resolve_tax("ice", D("10"), percentage_override="3011")


def test_ice_uses_ice_code_and_absolute_rate():
    resolved = resolve_tax("ice", D("-10"), ice_code=" 3023 ")
    assert (resolved.code, resolved.percentage_code, resolved.rate) == (
        "3",
        "3023",
        D("10"),
    )


def test_ice_with_fixed_amount_has_zero_rate():
    assert resolve_tax("ice", D("2"), amount_type="fixed", ice_code="3023").rate == 0


def test_irbpnr_has_a_fixed_code():
    resolved = resolve_tax("irbpnr", D("0.02"), amount_type="fixed")
    assert (resolved.code, resolved.percentage_code) == ("5", "5001")


def test_unknown_group_is_an_error_naming_the_tax():
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("withhold_vat", D("30"), name="Retención IVA")
    assert "Retención IVA" in str(exc.value)
    with pytest.raises(TaxMappingError):
        resolve_tax(False, D("0"))


def test_errors_carry_structured_data_for_translation():
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("vat15", D("15"), percentage_override="99", name="IVA X")
    assert (exc.value.kind, exc.value.name, exc.value.code) == (
        "invalid_iva_code",
        "IVA X",
        "99",
    )
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("ice", D("10"), name="ICE")
    assert exc.value.kind == "ice_code_required"
    with pytest.raises(TaxMappingError) as exc:
        resolve_tax("other", D("10"), name="Odd")
    assert (exc.value.kind, exc.value.name) == ("no_equivalent", "Odd")
