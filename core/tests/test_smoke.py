import re

import sri_ec


def test_package_imports_and_exposes_version():
    assert re.fullmatch(r"\d+\.\d+\.\d+", sri_ec.__version__)
