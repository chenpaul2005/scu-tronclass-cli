import json
import unittest

from fakes import FIXTURES, FakeHttp, resp

from scu_tronclass_cli.client import (
    BASE_URL,
    Http,
    LoginRejected,
    NotSignedIn,
    Response,
    TronClassError,
    login,
    parse_login_page,
    profile,
    safe_url,
)

CAS_URL = f"{BASE_URL}/cas/login?service=https%3A//tronclass.scu.edu.tw/login"
PROFILE = {"id": 1, "name": "測試學生", "nickname": "", "user_no": "00000000"}


def login_page() -> Response:
    return resp(200, CAS_URL, (FIXTURES / "cas_login.html").read_text(encoding="utf-8"))


class ParseLoginPageTest(unittest.TestCase):
    def test_reads_form_action_and_hidden_fields(self) -> None:
        form, message = parse_login_page(
            (FIXTURES / "cas_login.html").read_text(encoding="utf-8"), CAS_URL
        )
        assert form is not None
        self.assertTrue(form.action.startswith(f"{BASE_URL}/cas/login;jsessionid="))
        self.assertEqual(
            form.fields,
            {
                "lt": "LT-0000000-REDACTED-cas.scu.edu.tw",
                "execution": "e1s1",
                "_eventId": "submit",
                "submit": "登錄",
            },
        )
        self.assertEqual(message, "")

    def test_commented_out_captcha_is_ignored(self) -> None:
        form, _ = parse_login_page(
            (FIXTURES / "cas_login.html").read_text(encoding="utf-8"), CAS_URL
        )
        assert form is not None
        self.assertNotIn("captcha", form.fields)

    def test_reads_error_message(self) -> None:
        html = (FIXTURES / "cas_login_rejected.html").read_text(encoding="utf-8")
        form, message = parse_login_page(html, CAS_URL)
        self.assertIsNotNone(form)
        self.assertEqual(message, "帳號或密碼錯誤")

    def test_page_without_form(self) -> None:
        form, _ = parse_login_page("<html><body>首頁</body></html>", BASE_URL)
        self.assertIsNone(form)


class LoginTest(unittest.TestCase):
    def test_success_posts_form_and_returns_profile(self) -> None:
        http = FakeHttp(
            [
                ("GET", f"{BASE_URL}/login", resp(302, f"{BASE_URL}/login", Location=CAS_URL)),
                ("GET", f"{BASE_URL}/cas/login", login_page()),
                (
                    "POST",
                    f"{BASE_URL}/cas/login",
                    resp(302, CAS_URL, Location=f"{BASE_URL}/login?ticket=ST-1-REDACTED"),
                ),
                ("GET", f"{BASE_URL}/login?ticket=", resp(302, BASE_URL, Location="/user/index")),
                ("GET", f"{BASE_URL}/user/index", resp(200, f"{BASE_URL}/user/index", "<html/>")),
                (
                    "GET",
                    f"{BASE_URL}/api/profile",
                    resp(200, "", json.dumps(PROFILE), Content_Type="application/json"),
                ),
            ]
        )
        self.assertEqual(login(http, "00000000", "pw"), PROFILE)
        posts = [s for s in http.sent if s[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            posts[0][2],
            {
                "lt": "LT-0000000-REDACTED-cas.scu.edu.tw",
                "execution": "e1s1",
                "_eventId": "submit",
                "submit": "登錄",
                "username": "00000000",
                "password": "pw",
            },
        )

    def test_rejected_password(self) -> None:
        rejected = resp(
            200, CAS_URL, (FIXTURES / "cas_login_rejected.html").read_text(encoding="utf-8")
        )
        http = FakeHttp(
            [
                ("GET", f"{BASE_URL}/login", login_page()),
                ("POST", f"{BASE_URL}/cas/login", rejected),
            ]
        )
        with self.assertRaises(LoginRejected) as ctx:
            login(http, "00000000", "secret-pw")
        self.assertIn("帳號或密碼錯誤", str(ctx.exception))
        self.assertNotIn("secret-pw", str(ctx.exception))

    def test_rejected_with_401_status(self) -> None:
        http = FakeHttp(
            [
                ("GET", f"{BASE_URL}/login", login_page()),
                ("POST", f"{BASE_URL}/cas/login", resp(401, CAS_URL, login_page().body)),
            ]
        )
        with self.assertRaises(LoginRejected):
            login(http, "00000000", "pw")


class RedirectTest(unittest.TestCase):
    def test_does_not_follow_to_another_host(self) -> None:
        http = Http()
        with self.assertRaises(TronClassError) as ctx:
            http.follow(resp(302, BASE_URL, Location="https://evil.example/steal?ticket=ST-1"))
        self.assertIn("refusing", str(ctx.exception))
        self.assertNotIn("ST-1", str(ctx.exception))

    def test_refuses_plain_http(self) -> None:
        with self.assertRaises(TronClassError):
            Http().get("http://tronclass.scu.edu.tw/api/profile")


class ProfileTest(unittest.TestCase):
    def test_expired_session(self) -> None:
        for status in (401, 403, 302):
            http = FakeHttp([("GET", f"{BASE_URL}/api/profile", resp(status, ""))])
            with self.subTest(status=status), self.assertRaises(NotSignedIn):
                profile(http)

    def test_unexpected_shape(self) -> None:
        http = FakeHttp([("GET", f"{BASE_URL}/api/profile", resp(200, "", "[]"))])
        with self.assertRaises(TronClassError):
            profile(http)


class SafeUrlTest(unittest.TestCase):
    def test_drops_query(self) -> None:
        url = f"{BASE_URL}/login?ticket=ST-1-secret"
        self.assertEqual(safe_url(url), f"{BASE_URL}/login")


if __name__ == "__main__":
    unittest.main()
