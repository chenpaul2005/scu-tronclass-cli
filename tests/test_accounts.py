import contextlib
import io
import json
import unittest
from typing import Any
from unittest import mock

from fakes import FakeKeychain
from test_session import make_cookie

from scu_tronclass_cli import accounts, session
from scu_tronclass_cli.cli import main
from scu_tronclass_cli.client import Http, LoginRejected, NotSignedIn, TronClassError

PASSWORD = "pa55-very-secret"
PROFILES = {
    "0811111": {"id": 1, "name": "Main Student", "user_no": "0811111"},
    "0822222": {"id": 2, "name": "Alt Student", "user_no": "0822222"},
}


class FakeSite:
    """`cas_login` and `profile` without the network; sessions are cookies named `s-<user>`."""

    def __init__(self) -> None:
        self.logins: list[tuple[str, str]] = []
        self.valid: set[str] = set()  # cookie values the site still accepts
        self.reject = False

    def login(self, http: Http, username: str, password: str) -> dict[str, Any]:
        self.logins.append((username, password))
        if self.reject:
            raise LoginRejected("TronClass did not accept the student number or password")
        value = f"s-{username}-{len(self.logins)}"
        http.jar.set_cookie(make_cookie("session", value))
        self.valid.add(value)
        return PROFILES[username]

    def profile(self, http: Http) -> dict[str, Any]:
        for c in http.jar:
            if c.value in self.valid:
                return PROFILES[c.value.split("-")[1]]
        raise NotSignedIn("expired")


class AccountsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.keychain = FakeKeychain()
        self.site = FakeSite()
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(session, "_security", self.keychain))
        stack.enter_context(mock.patch.object(accounts, "cas_login", self.site.login))
        stack.enter_context(mock.patch.object(accounts, "fetch_profile", self.site.profile))
        stack.enter_context(mock.patch("scu_tronclass_cli.cli.fetch_profile", self.site.profile))
        self.addCleanup(stack.close)

    def cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def add_two(self) -> None:
        accounts.add("main", "0811111", PASSWORD)
        accounts.add("alt", "0822222", PASSWORD + "-alt")

    def test_add_saves_login_and_session_first_becomes_active(self) -> None:
        p, active = accounts.add("main", "0811111", PASSWORD)
        self.assertTrue(active)
        self.assertEqual(p["name"], "Main Student")
        self.assertEqual(session.load_login("main"), ("0811111", PASSWORD))
        self.assertIsNotNone(session.load("main"))
        _, active = accounts.add("alt", "0822222", "x")
        self.assertFalse(active)
        self.assertEqual(session.load_index()["active"], "main")

    def test_password_never_on_a_command_line(self) -> None:
        self.add_two()
        accounts.use("alt")
        for argv in self.keychain.argv:
            self.assertFalse(any(PASSWORD in part for part in argv), argv)

    def test_use_with_valid_session_does_not_sign_in(self) -> None:
        self.add_two()
        p, signed_in = accounts.use("alt")
        self.assertFalse(signed_in)
        self.assertEqual(p["user_no"], "0822222")
        self.assertEqual(len(self.site.logins), 2)  # the two `add`s only
        self.assertEqual(session.load_index()["active"], "alt")

    def test_use_with_expired_session_signs_in_once_with_saved_login(self) -> None:
        self.add_two()
        self.site.valid.clear()
        _, signed_in = accounts.use("alt")
        self.assertTrue(signed_in)
        self.assertEqual(self.site.logins[-1], ("0822222", PASSWORD + "-alt"))
        self.assertEqual(self.site.profile(Http(session.load("alt")))["user_no"], "0822222")

    def test_use_with_rejected_login_tries_once(self) -> None:
        self.add_two()
        self.site.valid.clear()
        self.site.reject = True
        with self.assertRaises(TronClassError) as ctx:
            accounts.use("alt")
        self.assertNotIsInstance(ctx.exception, LoginRejected)
        self.assertIn("accounts add alt", str(ctx.exception))
        self.assertEqual(len(self.site.logins), 3)
        self.assertEqual(session.load_index()["active"], "main")

    def test_use_without_saved_login_needs_the_user(self) -> None:
        session.save_index({"active": None, "accounts": {"old": {"name": None, "user_no": None}}})
        with self.assertRaises(NotSignedIn):
            accounts.use("old")

    def test_unknown_and_invalid_labels(self) -> None:
        self.add_two()
        with self.assertRaises(TronClassError):
            accounts.use("nobody")
        with self.assertRaises(TronClassError):
            accounts.resolve("nobody")
        with self.assertRaises(TronClassError):
            accounts.add("bad label; rm", "0811111", PASSWORD)

    def test_resolve(self) -> None:
        self.assertIsNone(accounts.resolve(None))  # no accounts: the original unnamed session
        self.add_two()
        self.assertEqual(accounts.resolve(None), "main")
        self.assertEqual(accounts.resolve("alt"), "alt")
        accounts.remove("main")
        with self.assertRaises(NotSignedIn):
            accounts.resolve(None)

    def test_remove_forgets_login_and_session(self) -> None:
        self.add_two()
        self.assertTrue(accounts.remove("alt"))
        self.assertIsNone(session.load_login("alt"))
        self.assertIsNone(session.load("alt"))
        self.assertNotIn("alt", session.load_index()["accounts"])
        self.assertFalse(accounts.remove("alt"))

    def test_cli_switch_and_list_json_have_no_password(self) -> None:
        self.add_two()
        code, out, _ = self.cli(["switch", "alt", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["user"]["user_no"], "0822222")
        code, out, _ = self.cli(["accounts", "--json"])
        data = json.loads(out)
        self.assertEqual(data["active"], "alt")
        self.assertEqual(
            [(a["label"], a["active"], a["login_saved"]) for a in data["accounts"]],
            [("alt", True, True), ("main", False, True)],
        )
        self.assertNotIn(PASSWORD, out)

    def test_cli_account_flag_runs_one_command_as_that_account(self) -> None:
        self.add_two()
        code, out, _ = self.cli(["--account", "alt", "doctor", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["account"], data["user"]["user_no"]), ("alt", "0822222"))
        self.assertEqual(session.load_index()["active"], "main")  # unchanged

    def test_cli_expired_session_hints_at_switch(self) -> None:
        self.add_two()
        self.site.valid.clear()
        code, _, err = self.cli(["doctor"])
        self.assertEqual(code, 2)
        self.assertIn("tronclass switch main", err)
        code, _, _ = self.cli(["switch", "main"])
        self.assertEqual(code, 0)
        code, out, _ = self.cli(["doctor"])
        self.assertEqual(code, 0)
        self.assertIn("account main", out)

    def test_cli_logout_keeps_saved_login(self) -> None:
        self.add_two()
        code, out, _ = self.cli(["logout"])
        self.assertEqual(code, 0)
        self.assertIn("account main", out)
        self.assertIsNone(session.load("main"))
        self.assertIsNotNone(session.load_login("main"))

    def test_add_needs_a_terminal(self) -> None:
        with mock.patch("sys.stdin.isatty", return_value=False):
            code, _, err = self.cli(["accounts", "add", "x"])
        self.assertEqual(code, 1)
        self.assertIn("interactive terminal", err)
        self.assertEqual(self.site.logins, [])


if __name__ == "__main__":
    unittest.main()
