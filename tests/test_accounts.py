import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from fakes import temp_home
from test_session import make_cookie

from scu_tronclass_cli import accounts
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


FILE = f"""
[main]
學號 = 0811111
密碼 = {PASSWORD}

[alt]
username: 0822222
password: {PASSWORD}-alt
"""


class ParseTest(unittest.TestCase):
    def test_values_are_taken_as_typed(self) -> None:
        a = accounts.parse("[主帳號]\n學號＝０８１１１１１\n密碼 = a=b #[x] \"'\\ c  \n")["主帳號"]
        self.assertEqual((a.username, a.password), ("0811111", "a=b #[x] \"'\\ c"))
        self.assertNotIn("a=b", repr(a))

    def test_template_is_an_empty_form(self) -> None:
        found = accounts.parse(accounts.TEMPLATE)
        self.assertEqual(list(found), ["main", "alt"])
        self.assertEqual({(a.username, a.password) for a in found.values()}, {("", "")})

    def test_errors_give_the_line_number_not_the_line(self) -> None:
        cases = {
            "line 1": f"密碼 = {PASSWORD}",
            "line 2": f"[main]\n{PASSWORD}",
            "line 3": f"[main]\n學號 = 1\n密碼{PASSWORD} = x",
            "used twice": "[main]\n[main]",
            "line 5 of accounts.txt is a second student number": (
                f"[main]\n學號 = 1\n密碼 = {PASSWORD}\n# [alt]\n學號 = 2\n密碼 = {PASSWORD}"
            ),
            "account name": f"[bad {PASSWORD}]",
        }
        for expected, text in cases.items():
            with self.subTest(expected), self.assertRaises(TronClassError) as ctx:
                accounts.parse(text)
            self.assertIn(expected, str(ctx.exception))
            self.assertNotIn(PASSWORD, str(ctx.exception))


class AccountsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.site = FakeSite()
        stack = contextlib.ExitStack()
        self.home = stack.enter_context(temp_home())
        stack.enter_context(mock.patch.object(accounts, "cas_login", self.site.login))
        stack.enter_context(mock.patch.object(accounts, "fetch_profile", self.site.profile))
        stack.enter_context(mock.patch("scu_tronclass_cli.cli.fetch_profile", self.site.profile))
        self.opened: list[Path] = []
        stack.enter_context(
            mock.patch.object(accounts, "open_editor", lambda p: self.opened.append(p) or True)
        )
        self.addCleanup(stack.close)

    def write(self, text: str = FILE, encoding: str = "utf-8") -> Path:
        self.home.mkdir(exist_ok=True)
        path = self.home / "accounts.txt"
        before = path.stat().st_mtime_ns if path.exists() else 0
        path.write_bytes(text.encode(encoding))
        os.utime(path, ns=(before + 10**9, before + 10**9))  # a later save, whatever the clock
        return path

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        for text in (out.getvalue(), err.getvalue()):
            self.assertNotIn(PASSWORD, text)
        return code, out.getvalue(), err.getvalue()

    def test_edit_creates_the_form_once_and_keeps_what_was_typed(self) -> None:
        code, out, _ = self.cli("accounts", "edit", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["created"])
        path = self.home / "accounts.txt"
        self.assertEqual(self.opened, [path])
        self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.write()
        _, out, _ = self.cli("accounts", "edit", "--json")
        self.assertFalse(json.loads(out)["created"])
        self.assertEqual(path.read_text(encoding="utf-8"), FILE)

    def test_login_before_filling_in(self) -> None:
        for _ in range(2):
            code, out, _ = self.cli("login", "--json")
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error"], "account_not_set_up")
            self.cli("accounts", "edit")
        self.write("[main]\n學號 = 0811111\n密碼 =\n")
        _, out, _ = self.cli("login", "--json")
        self.assertIn("no password", json.loads(out)["message"])
        self.assertEqual(self.site.logins, [])

    def test_login_then_read(self) -> None:
        self.write()
        code, _, err = self.cli("doctor")
        self.assertEqual(code, 2)
        self.assertIn("tronclass login", err)
        code, out, _ = self.cli("login", "--json")
        self.assertEqual((code, json.loads(out)["user"]["user_no"]), (0, "0811111"))
        self.assertEqual(self.site.logins, [("0811111", PASSWORD)])
        self.assertEqual(self.cli("doctor")[0], 0)
        self.assertNotIn(PASSWORD, (self.home / "sessions.json").read_text(encoding="utf-8"))

    def test_session_survives_deleting_the_password(self) -> None:
        self.write()
        self.cli("login")
        self.write("[main]\n學號 = 0811111\n密碼 =\n")
        self.assertEqual(self.cli("doctor")[0], 0)

    def test_session_is_not_used_for_another_student(self) -> None:
        self.write()
        self.cli("login")
        self.write(FILE.replace("0811111", "0822222"))
        self.assertEqual(self.cli("doctor")[0], 2)

    def test_rejected_login_is_not_repeated_until_the_file_changes(self) -> None:
        self.write()
        self.site.reject = True
        code, _, err = self.cli("login")
        self.assertEqual(code, 1)
        self.assertIn("accounts edit", err)
        self.assertIn("already rejected", self.cli("login")[2])
        self.assertIn("already rejected", self.cli("switch", "main")[2])
        self.assertEqual(len(self.site.logins), 1)
        self.write()
        self.site.reject = False
        self.assertEqual(self.cli("login")[0], 0)

    def test_rejected_password_with_autocorrected_characters(self) -> None:
        self.write("[main]\n學號 = 0811111\n密碼 = abc—def\n")
        self.site.reject = True
        _, _, err = self.cli("login")
        self.assertIn("long dash", err)
        self.assertNotIn("abc", err)

    def test_switch(self) -> None:
        self.write()
        self.cli("login")
        code, out, _ = self.cli("switch", "alt", "--json")
        data = json.loads(out)
        self.assertEqual((code, data["signed_in"], data["user"]["user_no"]), (0, True, "0822222"))
        _, out, _ = self.cli("switch", "main", "--json")
        self.assertFalse(json.loads(out)["signed_in"])
        self.assertEqual(len(self.site.logins), 2)
        self.assertEqual(self.cli("switch", "nobody")[0], 1)

    def test_account_flag_does_not_change_the_active_account(self) -> None:
        self.write()
        self.cli("login")
        _, _, err = self.cli("--account", "alt", "doctor")
        self.assertIn("tronclass --account alt login", err)
        self.assertEqual(self.cli("--account", "alt", "login")[0], 0)
        _, out, _ = self.cli("--account", "alt", "doctor", "--json")
        self.assertEqual(json.loads(out)["account"], "alt")
        _, out, _ = self.cli("doctor", "--json")
        self.assertEqual(json.loads(out)["account"], "main")

    def test_list_and_logout(self) -> None:
        self.write()
        self.cli("login")
        _, out, _ = self.cli("accounts", "--json")
        data = json.loads(out)
        self.assertEqual(data["active"], "main")
        self.assertEqual(
            [(a["label"], a["password_saved"], a["session_saved"]) for a in data["accounts"]],
            [("main", True, True), ("alt", True, False)],
        )
        self.assertEqual(self.cli("logout")[0], 0)
        self.assertEqual(self.cli("doctor")[0], 2)
        self.assertIn("no stored session", self.cli("logout")[1])

    def test_encodings_from_text_editors(self) -> None:
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(encoding):
                self.write(FILE.replace("\n", "\r\n"), encoding)
                self.assertEqual(accounts.load_accounts()["main"].password, PASSWORD)
        for bad in (FILE.encode("big5"), b"{\\rtf1 " + PASSWORD.encode()):
            self.write().write_bytes(bad)
            with self.assertRaises(TronClassError) as ctx:
                accounts.load_accounts()
            self.assertNotIn(PASSWORD, str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)


class OpenEditorTest(unittest.TestCase):
    def test_uses_the_plain_system_editor(self) -> None:
        path = Path("accounts.txt")
        with (
            mock.patch.object(accounts.sys, "platform", "darwin"),
            mock.patch.object(accounts.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            self.assertTrue(accounts.open_editor(path))
            self.assertEqual(run.call_args.args[0], ["open", "-a", "TextEdit", str(path)])
        with (
            mock.patch.object(accounts.sys, "platform", "win32"),
            mock.patch.object(accounts.subprocess, "Popen") as popen,
        ):
            self.assertTrue(accounts.open_editor(path))
            self.assertEqual(popen.call_args.args[0], ["notepad.exe", str(path)])
            popen.side_effect = FileNotFoundError
            self.assertFalse(accounts.open_editor(path))


if __name__ == "__main__":
    unittest.main()
