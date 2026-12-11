from datetime import date

import pytest

from sri_ec.access_key import (
    AccessKey,
    build_access_key,
    is_valid_access_key,
    mod11_check_digit,
    numeric_code_for,
    parse_access_key,
)
from sri_ec.catalogs import DocumentType, Environment

# Sample key from the ficha técnica v2.34 (factura example).
FICHA_KEY = "2110201101179900001200110020010000000011234567814"


def _kwargs(**overrides):
    base = {
        "issue_date": date(2011, 10, 21),
        "doc_type": "01",
        "ruc": "1799000012001",
        "environment": "1",
        "establishment": "002",
        "emission_point": "001",
        "sequential": "000000001",
        "numeric_code": "12345678",
    }
    base.update(overrides)
    return base


class TestMod11:
    def test_ficha_worked_example(self):
        # Ficha 5.2: "41261533" -> sum 104, 104 mod 11 = 5, 11 - 5 = 6.
        assert mod11_check_digit("41261533") == "6"

    def test_eleven_maps_to_zero(self):
        assert mod11_check_digit("0") == "0"  # sum 0 -> 11 - 0 = 11 -> 0

    def test_ten_maps_to_one(self):
        assert mod11_check_digit("6") == "1"  # 6*2 = 12, 12 mod 11 = 1 -> 10 -> 1

    def test_weights_cycle_from_the_right(self):
        # Eight digits wrap the 2..7 weights: 1*3 + 1*2 + 1*7 + 1*6 + 1*5 + 1*4 + 1*3
        # + 1*2 = 32; 32 mod 11 = 10; 11 - 10 = 1.
        assert mod11_check_digit("11111111") == "1"

    @pytest.mark.parametrize("bad", ["", "12a4", "12 4", None, 123])
    def test_rejects_non_digit_input(self, bad):
        with pytest.raises(ValueError, match="digits"):
            mod11_check_digit(bad)


class TestBuild:
    def test_reproduces_ficha_sample_key(self):
        assert build_access_key(**_kwargs()) == FICHA_KEY

    def test_accepts_enums_and_integer_sequential(self):
        key = build_access_key(
            **_kwargs(
                doc_type=DocumentType.FACTURA,
                environment=Environment.PRUEBAS,
                sequential=1,
            )
        )
        assert key == FICHA_KEY

    def test_key_has_49_digits_and_a_valid_check_digit(self):
        key = build_access_key(**_kwargs(sequential=987654321))
        assert len(key) == 49
        assert key[-1] == mod11_check_digit(key[:-1])

    @pytest.mark.parametrize(
        ("field", "value", "message"),
        [
            ("ruc", "179900001200", "ruc"),
            ("ruc", "17990000120AB", "ruc"),
            ("establishment", "2", "establishment"),
            ("establishment", "0002", "establishment"),
            ("emission_point", "01", "emission_point"),
            ("sequential", "1", "sequential"),
            ("sequential", "0000000001", "sequential"),
            ("sequential", 0, "sequential"),
            ("sequential", 1_000_000_000, "sequential"),
            ("sequential", -3, "sequential"),
            ("sequential", 1.5, "sequential"),
            ("numeric_code", "1234567", "numeric_code"),
            ("numeric_code", "1234567X", "numeric_code"),
            ("doc_type", "02", "doc_type"),
            ("environment", "3", "environment"),
            ("emission_type", "2", "emission_type"),
            ("issue_date", "2011-10-21", "issue_date"),
        ],
    )
    def test_rejects_invalid_fields(self, field, value, message):
        with pytest.raises(ValueError, match=message):
            build_access_key(**_kwargs(**{field: value}))


class TestNumericCode:
    ARGS = ("1799000012001", "01", "002", "001", 1)

    def test_is_deterministic_and_eight_digits(self):
        first = numeric_code_for(*self.ARGS)
        assert first == numeric_code_for(*self.ARGS)
        assert len(first) == 8
        assert first.isdigit()

    def test_sequential_representation_does_not_matter(self):
        assert numeric_code_for(
            "1799000012001", "01", "002", "001", 1
        ) == numeric_code_for("1799000012001", "01", "002", "001", "000000001")

    def test_varies_with_the_document_identity(self):
        codes = {
            numeric_code_for("1799000012001", "01", "002", "001", n)
            for n in range(1, 50)
        }
        assert len(codes) > 40

    def test_known_value_is_stable_across_releases(self):
        # Guards the algorithm: changing it would change keys of resent documents.
        assert numeric_code_for(*self.ARGS) == "73730656"

    def test_validates_inputs(self):
        with pytest.raises(ValueError, match="ruc"):
            numeric_code_for("123", "01", "002", "001", 1)


class TestParse:
    def test_parses_ficha_sample_key(self):
        parsed = parse_access_key(FICHA_KEY)
        assert parsed == AccessKey(
            issue_date=date(2011, 10, 21),
            doc_type=DocumentType.FACTURA,
            ruc="1799000012001",
            environment=Environment.PRUEBAS,
            establishment="002",
            emission_point="001",
            sequential="000000001",
            numeric_code="12345678",
            emission_type="1",
            check_digit="4",
        )
        assert parsed.series == "002001"
        assert str(parsed) == FICHA_KEY

    def test_round_trips_built_keys(self):
        key = build_access_key(**_kwargs(sequential=123456789, doc_type="04"))
        assert parse_access_key(key).sequential == "123456789"

    @pytest.mark.parametrize(
        ("key", "message"),
        [
            (FICHA_KEY[:-1], "49"),
            (FICHA_KEY + "0", "49"),
            (FICHA_KEY[:-1] + "X", "digits"),
            (FICHA_KEY[:-1] + "3", "check digit"),
            (None, "string"),
            (2110201101179900001200110020010000000011234567814, "string"),
        ],
    )
    def test_rejects_malformed_keys(self, key, message):
        with pytest.raises(ValueError, match=message):
            parse_access_key(key)

    def test_rejects_impossible_dates(self):
        body = "31022011" + FICHA_KEY[8:48]
        key = body + mod11_check_digit(body)
        with pytest.raises(ValueError, match="date"):
            parse_access_key(key)

    def test_rejects_unknown_document_type_and_environment(self):
        for body in (
            FICHA_KEY[:8] + "02" + FICHA_KEY[10:48],
            FICHA_KEY[:23] + "9" + FICHA_KEY[24:48],
        ):
            with pytest.raises(ValueError, match="document type|environment"):
                parse_access_key(body + mod11_check_digit(body))

    def test_rejects_unknown_emission_type(self):
        body = FICHA_KEY[:47] + "2"
        with pytest.raises(ValueError, match="emission type"):
            parse_access_key(body + mod11_check_digit(body))


class TestIsValid:
    def test_true_for_ficha_key(self):
        assert is_valid_access_key(FICHA_KEY) is True

    @pytest.mark.parametrize("key", ["", "123", FICHA_KEY[:-1] + "0", None, 5])
    def test_false_for_garbage(self, key):
        assert is_valid_access_key(key) is False


class TestFormatSequential:
    def test_pads_integers_and_keeps_nine_digit_strings(self):
        from sri_ec.access_key import format_sequential

        assert format_sequential(42) == "000000042"
        assert format_sequential("000000042") == "000000042"

    def test_rejects_zero_string_and_booleans(self):
        from sri_ec.access_key import format_sequential

        with pytest.raises(ValueError, match="sequential"):
            format_sequential("000000000")
        with pytest.raises(ValueError, match="sequential"):
            format_sequential(True)
