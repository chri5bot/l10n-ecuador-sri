import pytest

from sri_ec.errors import CATALOG, Action, classify

FICHA_ERROR_CODES = [
    2, 10, 26, 27, 28, 35, 36, 37, 39, 40, 43, 45, 46, 47, 48, 49, 50, 52,
    56, 57, 58, 63, 65, 67, 70, 80, 82, 92,
]  # fmt: skip
FICHA_WARNING_CODES = [59, 60, 62, 68]


def test_catalog_covers_every_code_of_the_ficha_tables():
    assert set(CATALOG) == set(FICHA_ERROR_CODES + FICHA_WARNING_CODES)


@pytest.mark.parametrize("code", sorted(CATALOG))
def test_every_entry_is_fully_described_and_classified(code):
    entry = CATALOG[code]
    assert entry.code == code
    assert entry.sri_text.strip()
    assert entry.summary.strip()
    assert isinstance(entry.action, Action)


@pytest.mark.parametrize(
    ("code", "action"),
    [
        (2, Action.STOP),
        (10, Action.STOP),
        (26, Action.FIX_DOCUMENT),
        (27, Action.STOP),
        (28, Action.STOP),
        (35, Action.FIX_DOCUMENT),
        (36, Action.FIX_DOCUMENT),
        (37, Action.STOP),
        (39, Action.FIX_DOCUMENT),
        (40, Action.STOP),
        (43, Action.QUERY_AUTHORIZATION),
        (45, Action.STOP),
        (46, Action.STOP),
        (50, Action.RETRY_LATER),
        (52, Action.FIX_DOCUMENT),
        (56, Action.STOP),
        (57, Action.STOP),
        (63, Action.STOP),
        (70, Action.QUERY_AUTHORIZATION),
        (80, Action.FIX_DOCUMENT),
        (59, Action.WARNING),
        (60, Action.WARNING),
        (62, Action.WARNING),
        (68, Action.WARNING),
    ],
)
def test_classification(code, action):
    assert classify(code).action is action


def test_classify_accepts_string_identifiers_with_whitespace():
    assert classify(" 35 ").code == 35


@pytest.mark.parametrize("raw", ["999", "abc", "", None])
def test_unknown_identifiers_are_a_safe_stop(raw):
    entry = classify(raw)
    assert entry.action is Action.STOP
    assert entry.code is None
