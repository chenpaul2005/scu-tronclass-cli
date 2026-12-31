"""Test doubles: canned responses instead of live TronClass calls."""

import contextlib
import json
import os
import tempfile
import threading
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any
from unittest import mock

from scu_tronclass_cli.client import Http, Response

FIXTURES = Path(__file__).parent / "fixtures"


def resp(status: int, url: str, body: str | bytes = b"", **headers: str) -> Response:
    msg = Message()
    headers.setdefault("Content_Type", "text/html; charset=UTF-8")
    for k, v in headers.items():
        msg[k.replace("_", "-")] = v
    return Response(status, url, msg, body.encode() if isinstance(body, str) else body)


def ok_json(obj: Any) -> Response:
    return resp(200, "", json.dumps(obj, ensure_ascii=False), Content_Type="application/json")


def fixture_json(name: str) -> Response:
    return resp(200, "", (FIXTURES / "api" / name).read_bytes(), Content_Type="application/json")


class FakeHttp(Http):
    """Answers from a script of (method, url-prefix) -> Response; records what was sent.

    Each route answers once. Thread-safe, because commands send a few GETs at once.
    """

    def __init__(self, routes: list[tuple[str, str, Response]]) -> None:
        super().__init__()
        self.routes = list(routes)
        self.sent: list[tuple[str, str, dict[str, str] | None]] = []
        self.bodies: list[tuple[str, str, bytes | None, str | None]] = []
        self._lock = threading.Lock()

    def request(self, method, url, *, data=None, body=None, content_type=None, **_):  # noqa: ANN001
        with self._lock:
            self.sent.append((method, url, data))
            self.bodies.append((method, url, body, content_type))
            for i, (m, prefix, r) in enumerate(self.routes):
                if m == method and url.startswith(prefix):
                    del self.routes[i]
                    return r
        raise AssertionError(f"unexpected {method} {url}")


@contextlib.contextmanager
def temp_home() -> Iterator[Path]:
    """An empty login folder, so tests never touch the real one."""
    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.dict(os.environ, {"TRONCLASS_HOME": str(Path(tmp) / "login")}),
    ):
        yield Path(tmp) / "login"
