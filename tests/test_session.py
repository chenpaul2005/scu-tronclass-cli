import base64
import http.cookiejar
import subprocess
import unittest
from unittest import mock

from scu_tronclass_cli import session
from scu_tronclass_cli.client import TronClassError


def make_cookie(name: str, value: str, path: str = "/") -> http.cookiejar.Cookie:
    return http.cookiejar.Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain="tronclass.scu.edu.tw",
        domain_specified=False,
        domain_initial_dot=False,
        path=path,
        path_specified=True,
        secure=True,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": None},
    )


def done(returncode: int = 0, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


class CookieRoundTripTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        jar = http.cookiejar.CookieJar()
        jar.set_cookie(make_cookie("session", "abc"))
        jar.set_cookie(make_cookie("CASTGC", "TGT-1", path="/cas"))
        back = session.load_cookies(session.dump_cookies(jar))
        got = sorted(
            (c.name, c.value, c.path, c.secure, c.has_nonstandard_attr("HttpOnly")) for c in back
        )
        self.assertEqual(
            got, [("CASTGC", "TGT-1", "/cas", True, True), ("session", "abc", "/", True, True)]
        )

    def test_garbage_is_reported(self) -> None:
        with self.assertRaises(TronClassError):
            session.load_cookies("not json")


class KeychainTest(unittest.TestCase):
    def test_save_sends_secret_on_stdin_not_argv(self) -> None:
        jar = http.cookiejar.CookieJar()
        jar.set_cookie(make_cookie("session", "very-secret"))
        secret = base64.b64encode(session.dump_cookies(jar).encode()).decode()
        calls: list[tuple[list[str], str | None]] = []

        def fake_run(cmd, input=None, **kw):  # noqa: A002, ANN001
            calls.append((cmd, input))
            return done(stdout=secret + "\n") if "find-generic-password" in cmd else done()

        with mock.patch.object(subprocess, "run", fake_run):
            session.save(jar)
        add_cmd, add_stdin = calls[0]
        self.assertEqual(add_cmd, ["/usr/bin/security", "-i"])
        self.assertIn(secret, add_stdin or "")
        for cmd, _ in calls:
            self.assertFalse(any(secret in part or "very-secret" in part for part in cmd))

    def test_save_fails_when_read_back_differs(self) -> None:
        with (
            mock.patch.object(subprocess, "run", return_value=done(stdout="other")),
            self.assertRaises(TronClassError),
        ):
            session.save(http.cookiejar.CookieJar())

    def test_load_missing_returns_none(self) -> None:
        with mock.patch.object(subprocess, "run", return_value=done(44)):
            self.assertIsNone(session.load())

    def test_delete_missing_returns_false(self) -> None:
        with mock.patch.object(subprocess, "run", return_value=done(44)):
            self.assertFalse(session.delete())


if __name__ == "__main__":
    unittest.main()
