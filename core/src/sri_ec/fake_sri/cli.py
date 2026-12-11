"""Command line entry point: ``python -m sri_ec.fake_sri --port 8090``."""

from __future__ import annotations

import argparse
import contextlib
from collections.abc import Sequence

from .scenarios import SCENARIOS
from .server import ENV_SCENARIO, FakeSriServer


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sri_ec.fake_sri", description="Fake SRI SOAP server (pruebas)."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default=None,
        help=f"default scenario (env {ENV_SCENARIO}); default: authorized",
    )
    args = parser.parse_args(argv)
    server = FakeSriServer(args.host, args.port, args.scenario)
    print(f"fake SRI listening on {args.host}:{args.port}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0
