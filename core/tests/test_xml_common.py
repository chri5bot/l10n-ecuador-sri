from decimal import Decimal as D

import pytest

from sri_ec.xml import XmlBuildError
from sri_ec.xml._common import clean_text, fmt_decimal, fmt_money


class TestCleanText:
    def test_keeps_ordinary_text_untouched(self):
        assert clean_text("Café Ñandú & Cía <S.A.>") == "Café Ñandú & Cía <S.A.>"

    def test_removes_control_characters(self):
        assert clean_text("a\x00b\x07c\x0bd\x1fe\x7ff") == "abcdef"

    def test_newlines_and_tabs_become_one_space(self):
        assert clean_text("line1\r\n\r\nline2\tline3") == "line1 line2 line3"

    def test_trims_and_collapses_whitespace(self):
        assert clean_text("  a    b  ") == "a b"

    def test_removes_noncharacters_and_lone_surrogates(self):
        assert clean_text("a￾b￿c\ud800d") == "abcd"

    def test_normalizes_to_nfc(self):
        assert clean_text("Café") == "Café"

    def test_raises_when_nothing_is_left(self):
        with pytest.raises(XmlBuildError, match="empty"):
            clean_text("\x00\n\t ", name="descripcion")

    def test_error_names_the_field(self):
        with pytest.raises(XmlBuildError, match="descripcion"):
            clean_text("\x00", name="descripcion")


class TestNumbers:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (D("1"), "1.00"),
            (D("0"), "0.00"),
            (D("2.345"), "2.35"),
            (D("2.344"), "2.34"),
            (D("0.005"), "0.01"),
            (D("1234567.1"), "1234567.10"),
        ],
    )
    def test_money_has_two_decimals_half_up(self, value, text):
        assert fmt_money(value) == text

    @pytest.mark.parametrize(
        ("value", "places", "text"),
        [
            (D("3.5"), 6, "3.50"),
            (D("2"), 6, "2.00"),
            (D("12.345678"), 6, "12.345678"),
            (D("0.1234565"), 6, "0.123457"),
            (D("12.340000"), 6, "12.34"),
            (D("0.125"), 2, "0.13"),
            (D("7"), 2, "7.00"),
        ],
    )
    def test_decimal_keeps_two_to_places_decimals(self, value, places, text):
        assert fmt_decimal(value, places) == text
