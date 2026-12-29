"""Test doubles: canned responses instead of live TronClass calls."""

import json
import threading
from email.message import Message
from pathlib import Path
from typing import Any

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


class FakeKeychain:
    """Stands in for `session._security`: a dict instead of the login Keychain.

    Records every argv, so tests can check no secret was ever on a command line.
    """

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.argv: list[list[str]] = []

    def __call__(self, args: list[str], *, stdin: str | None = None):  # noqa: ANN204
        import subprocess

        self.argv.append(list(args))

        def done(code: int = 0, out: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, code, out, "")

        if args == ["-i"]:
            parts = (stdin or "").split()
            assert parts[0] == "add-generic-password", parts
            self.items[parts[parts.index("-a") + 1]] = parts[parts.index("-w") + 1]
            return done()
        key = args[args.index("-a") + 1]
        if args[0] == "find-generic-password":
            if key not in self.items:
                return done(44)
            return done(out=self.items[key] + "\n" if "-w" in args else "")
        if args[0] == "delete-generic-password":
            return done() if self.items.pop(key, None) is not None else done(44)
        raise AssertionError(f"unexpected security call {args}")
