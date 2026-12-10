"""Access keys from the text of the SRI "comprobantes recibidos" download."""

from __future__ import annotations

import re

from sri_ec.access_key import KEY_LENGTH, mod11_check_digit

_DIGIT_RUN = re.compile(rf"(?<![0-9])[0-9]{{{KEY_LENGTH}}}(?![0-9])", re.ASCII)


def access_keys_from_text(text: str | bytes) -> list[str]:
    """Unique access keys in ``text``, in order of first appearance.

    Format-agnostic: every run of exactly 49 digits whose mod-11 check digit is
    valid counts, whatever the columns or separators around it.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    keys: dict[str, None] = {}
    for match in _DIGIT_RUN.finditer(text):
        key = match.group()
        if mod11_check_digit(key[:-1]) == key[-1]:
            keys.setdefault(key)
    return list(keys)
