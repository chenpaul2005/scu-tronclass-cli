"""HTTP client for TronClass: cookies, no blind redirects, errors without secrets."""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
from typing import Any

from scu_tronclass_cli import __version__

BASE_URL = "https://tronclass.scu.edu.tw"
HOST = urllib.parse.urlsplit(BASE_URL).hostname
TIMEOUT_SECONDS = 20
MAX_REDIRECTS = 10
USER_AGENT = f"scu-tronclass-cli/{__version__} (+on-demand student client)"


class TronClassError(Exception):
    """An error safe to show: it never contains a password, cookie or ticket."""


class NotSignedIn(TronClassError):
    """No session, or the session is no longer valid."""


class LoginRejected(TronClassError):
    """CAS showed the login form again after a submit."""


@dataclass
class Response:
    status: int
    url: str
    headers: Message
    body: bytes

    def header(self, name: str) -> str | None:
        return self.headers.get(name)

    def text(self) -> str:
        charset = self.headers.get_content_charset() or "utf-8"
        return self.body.decode(charset, errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError as exc:
            raise TronClassError(f"expected JSON from {safe_url(self.url)}") from exc


def safe_url(url: str) -> str:
    """Scheme, host and path only: query strings can carry CAS tickets."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class Http:
    """One cookie jar, one host, redirects returned to the caller instead of followed."""

    def __init__(self, jar: http.cookiejar.CookieJar | None = None) -> None:
        self.jar = jar if jar is not None else http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None = None,
        body: bytes | None = None,
        content_type: str | None = None,
        accept: str = "application/json",
        timeout: float = TIMEOUT_SECONDS,
    ) -> Response:
        """Send one request. `data` is form-encoded; `body` is sent as is with `content_type`."""
        _check_host(url)
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            content_type = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", accept)
        if body is not None and content_type:
            req.add_header("Content-Type", content_type)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return Response(resp.status, resp.url, resp.headers, resp.read())
        except urllib.error.HTTPError as exc:
            # 3xx (redirects are not followed) and 4xx/5xx arrive here.
            with exc:
                return Response(exc.code, url, exc.headers, exc.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise TronClassError(f"cannot reach {safe_url(url)}: {reason}") from None

    def get(self, url: str, *, accept: str = "application/json") -> Response:
        return self.request("GET", url, accept=accept)

    def send_json(self, method: str, url: str, payload: Any) -> Response:
        body = json.dumps(payload, ensure_ascii=False).encode()
        return self.request(method, url, body=body, content_type="application/json;charset=UTF-8")

    def follow(self, resp: Response, *, accept: str = "text/html") -> Response:
        """Follow GET redirects, but only within the TronClass host."""
        for _ in range(MAX_REDIRECTS):
            if resp.status not in (301, 302, 303, 307, 308):
                return resp
            location = resp.header("Location")
            if not location:
                raise TronClassError(f"redirect without Location from {safe_url(resp.url)}")
            resp = self.get(urllib.parse.urljoin(resp.url, location), accept=accept)
        raise TronClassError("too many redirects")


def _check_host(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != HOST:
        raise TronClassError(f"refusing to send the session to {safe_url(url)}")


# --- CAS login ------------------------------------------------------------------------


@dataclass
class LoginForm:
    action: str
    fields: dict[str, str]


class _FormParser(HTMLParser):
    """Reads the CAS form `fm1` and any `.errors` message on the page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.action: str | None = None
        self.fields: dict[str, str] = {}
        self.has_password = False
        self.errors: list[str] = []
        self._in_form = False
        self._error_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form" and a.get("id") == "fm1":
            self._in_form = True
            self.action = a.get("action", "")
        elif tag == "input" and self._in_form:
            name = a.get("name")
            if a.get("type") == "password":
                self.has_password = True
            elif name and a.get("type") in ("hidden", "submit"):
                self.fields[name] = a.get("value", "")
        if self._error_depth:
            self._error_depth += 1
        elif "errors" in a.get("class", "").split():
            self._error_depth = 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._in_form = False
        if self._error_depth:
            self._error_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._error_depth and data.strip():
            self.errors.append(data.strip())


def parse_login_page(html: str, page_url: str) -> tuple[LoginForm | None, str]:
    """Return the login form (None if the page has none) and any error text shown."""
    parser = _FormParser()
    parser.feed(html)
    message = " ".join(parser.errors)
    if parser.action is None or not parser.has_password:
        return None, message
    action = urllib.parse.urljoin(page_url, parser.action)
    return LoginForm(action=action, fields=parser.fields), message


def login(http: Http, username: str, password: str) -> dict[str, Any]:
    """Sign in through CAS and return `/api/profile`. Cookies end up in `http.jar`."""
    page = http.follow(http.get(f"{BASE_URL}/login", accept="text/html"))
    if page.status != 200:
        raise TronClassError(f"login page returned HTTP {page.status}")
    form, _ = parse_login_page(page.text(), page.url)
    if form is None:
        raise TronClassError(
            "no recognisable CAS form on the login page; the site may have changed"
        )

    fields = dict(form.fields)
    fields["username"] = username
    fields["password"] = password
    result = http.follow(http.request("POST", form.action, data=fields, accept="text/html"))

    # CAS answers a bad password by showing the form again (status 200 or 401).
    again, message = parse_login_page(result.text(), result.url)
    if again is not None:
        detail = f": {message}" if message else ""
        raise LoginRejected(f"TronClass did not accept the student number or password{detail}")
    if result.status != 200:
        raise TronClassError(f"login ended at {safe_url(result.url)} with HTTP {result.status}")
    return profile(http)


EXPIRED = "not signed in or the session has expired; run `tronclass login`"


def get_json(http: Http, path: str) -> Any:
    """`GET` a path under BASE_URL and decode JSON, with errors a person can act on.

    `path` may carry a query string; error messages show the path only.
    """
    resp = http.get(f"{BASE_URL}{path}")
    shown = path.split("?", 1)[0]
    if resp.status == 401 or 300 <= resp.status < 400:
        raise NotSignedIn(EXPIRED)
    if resp.status == 403:
        raise TronClassError(f"TronClass refused access to {shown} (HTTP 403)")
    if resp.status == 404:
        raise TronClassError(f"{shown} was not found (HTTP 404); check the id")
    if resp.status != 200:
        raise TronClassError(f"{shown} returned HTTP {resp.status}")
    return resp.json()


def profile(http: Http) -> dict[str, Any]:
    """`GET /api/profile`; raises NotSignedIn when the session is missing or expired."""
    resp = http.get(f"{BASE_URL}/api/profile")
    if resp.status in (401, 403) or (300 <= resp.status < 400):
        raise NotSignedIn(EXPIRED)
    if resp.status != 200:
        raise TronClassError(f"/api/profile returned HTTP {resp.status}")
    data = resp.json()
    if not isinstance(data, dict) or "id" not in data:
        raise TronClassError("/api/profile returned an unexpected shape")
    return data
