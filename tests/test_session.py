import http.cookiejar
import json
import os
import unittest

from fakes import temp_home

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


class CookieRoundTripTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        jar = http.cookiejar.CookieJar()
        jar.set_cookie(make_cookie("session", "abc"))
        jar.set_cookie(make_cookie("CASTGC", "TGT-1", path="/cas"))
        back = session.load_cookies(json.loads(json.dumps(session.dump_cookies(jar))))
        got = sorted(
            (c.name, c.value, c.path, c.secure, c.has_nonstandard_attr("HttpOnly")) for c in back
        )
        self.assertEqual(
            got, [("CASTGC", "TGT-1", "/cas", True, True), ("session", "abc", "/", True, True)]
        )

    def test_garbage_is_reported(self) -> None:
        with self.assertRaises(TronClassError):
            session.load_cookies([{"name": "x"}])


class StateTest(unittest.TestCase):
    def test_round_trip_and_private(self) -> None:
        with temp_home() as home:
            state = {"active": "main", "accounts": {"main": {"name": "測試"}}}
            session.save_state(state)
            self.assertEqual(session.load_state(), state)
            self.assertEqual([p.name for p in home.iterdir()], ["sessions.json"])
            if os.name == "posix":
                self.assertEqual((home / "sessions.json").stat().st_mode & 0o777, 0o600)
                self.assertEqual(home.stat().st_mode & 0o777, 0o700)

    def test_missing_or_damaged_is_empty(self) -> None:
        with temp_home() as home:
            empty = {"active": None, "accounts": {}}
            self.assertEqual(session.load_state(), empty)
            home.mkdir()
            for text in ("{", "[]", '{"accounts": 3}'):
                (home / "sessions.json").write_text(text)
                self.assertEqual(session.load_state(), empty)


if __name__ == "__main__":
    unittest.main()
