"""Threaded HTTP server wrapper around :class:`FakeSriApp`."""

from __future__ import annotations

import os
import threading
from socketserver import ThreadingMixIn
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from sri_ec.access_key import is_valid_access_key

from .app import FakeSriApp
from .scenarios import AUTHORIZED, State, parse_rule

ENV_SCENARIO = "FAKE_SRI_SCENARIO"


class _ThreadingServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass


class FakeSriServer:
    """Fake SRI. ``port=0`` picks a free port (use :attr:`url` after ``start``)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        default_scenario: str | None = None,
    ):
        scenario = default_scenario or os.environ.get(ENV_SCENARIO) or AUTHORIZED
        self.state = State(default=parse_rule(scenario))
        self.app = FakeSriApp(self.state)
        self.host = host
        self.port = port
        self._httpd: WSGIServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle ----------------------------------------------------------------

    def _bind(self) -> WSGIServer:
        httpd = make_server(
            self.host,
            self.port,
            self.app,
            server_class=_ThreadingServer,
            handler_class=_QuietHandler,
        )
        self.port = httpd.server_address[1]
        self._httpd = httpd
        return httpd

    def serve_forever(self) -> None:
        httpd = self._bind()
        try:
            httpd.serve_forever()
        finally:
            httpd.server_close()

    def start(self) -> FakeSriServer:
        httpd = self._bind()
        self._thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> FakeSriServer:
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host  # noqa: S104
        return f"http://{host}:{self.port}"

    # -- test helpers --------------------------------------------------------------

    @property
    def received(self) -> dict[str, bytes]:
        with self.state.lock:
            return {k: r.xml for k, r in self.state.records.items()}

    def set_scenario(self, access_key: str, scenario: str, **options: Any) -> None:
        """Set the scenario for an access key (or ``"*"``); options as in the docs."""
        rule = parse_rule(dict(options, scenario=scenario))
        with self.state.lock:
            self.state.rules[access_key] = rule

    def register_voucher(
        self, access_key: str, xml: bytes | str, *, authorized: bool = True
    ) -> None:
        """Serve a supplier voucher under ``access_key`` like the real SRI would."""
        if not is_valid_access_key(access_key):
            raise ValueError(f"not a valid access key: {access_key!r}")
        data = xml.encode("utf-8") if isinstance(xml, str) else xml
        self.state.register_voucher(access_key, data, authorized)

    def reset(self) -> None:
        self.state.reset()
