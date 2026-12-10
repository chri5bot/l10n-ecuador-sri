#!/usr/bin/env python3
"""Drop the third-party banner image oca-gen-addon-readme writes into README.rst and index.html."""

import pathlib
import re
import sys

RST = re.compile(
    r"\.\. image:: https://odoo-community\.org/readme-banner-image\n(?:   :.*\n)*\n"
)
HTML = re.compile(
    r'<a class="reference external image-reference"[^>]*odoo-community\.org/get-involved[^>]*>\s*<img[^>]*readme-banner-image[^>]*/>\s*</a>\s*',
    re.S,
)

HTML_EMAIL = re.compile(r" \(goodger@python\.org\)")

status = 0
# The global exclude hides the generated files from pre-commit, so the hook finds them itself.
root = pathlib.Path(__file__).resolve().parent.parent
names = [*root.glob("*/README.rst"), *root.glob("*/static/description/index.html")]
for name in names:
    path = pathlib.Path(name)
    text = path.read_text(encoding="utf-8")
    new = (HTML if path.suffix == ".html" else RST).sub("", text)
    if path.suffix == ".html":
        new = HTML_EMAIL.sub("", new)
    if new != text:
        path.write_text(new, encoding="utf-8")
        status = 1
sys.exit(status)
