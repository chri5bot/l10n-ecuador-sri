"""Local fake of the SRI offline web services for tests."""

from .cli import main
from .scenarios import SCENARIOS
from .server import FakeSriServer

__all__ = ["SCENARIOS", "FakeSriServer", "main"]
