"""Skip marker for the checks that compare shipped tables with official texts.

The SRI and Supercias texts are not shipped (see docs/research/SOURCES.md). A test that
needs one is reported as skipped, never as passed, when the file is absent.
"""

from pathlib import Path

import pytest

RESEARCH = Path(__file__).parents[2] / "docs/research"


def needs_official_text(relative: str):
    return pytest.mark.skipif(
        not (RESEARCH / relative).is_file(),
        reason=f"official text docs/research/{relative} is not present "
        "(see docs/research/SOURCES.md)",
    )
