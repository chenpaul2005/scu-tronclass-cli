"""Keychain storage: TronClass cookies per account, saved logins, and the account index.

Everything lives in the macOS login Keychain under the service `tronclass-cli`:

- `session`            cookies when no named account is in use (the original layout)
- `session.<label>`    cookies of a named account
- `login.<label>`      student number and password of a named account, saved by
                       `tronclass accounts add` only; read here, never printed
- `accounts`           the index: labels, display names, the active label

Secrets are written through `security -i` on stdin, so they never appear in argv.
"""

from __future__ import annotations

import base64
import http.cookiejar
import json
import re
import subprocess
from typing import Any

from scu_tronclass_cli.client import TronClassError

SERVICE = "tronclass-cli"  # predates the current name; changing it orphans saved logins
ACCOUNT = "session"
INDEX = "accounts"
_NOT_FOUND = 44  # `security` exit status for a missing item
_LABEL = re.compile(r"[A-Za-z0-9_-]{1,32}")

_FIELDS = (
    "version",
    "name",
    "value",
    "port",
    "port_specified",
    "domain",
    "domain_specified",
    "domain_initial_dot",
    "path",
    "path_specified",
    "secure",
    "expires",
    "discard",
    "comment",
    "comment_url",
)


def check_label(label: str) -> str:
    """Labels go into `security` command lines: letters, digits, `_` and `-` only."""
    if not _LABEL.fullmatch(label):
        raise TronClassError(
            f"invalid account label {label!r}: use 1-32 letters, digits, '_' or '-'"
        )
    return label


def _session_key(label: str | None) -> str:
    return ACCOUNT if label is None else f"session.{check_label(label)}"


def _login_key(label: str) -> str:
    return f"login.{check_label(label)}"


def dump_cookies(jar: http.cookiejar.CookieJar) -> str:
    cookies = []
    for c in jar:
        item = {f: getattr(c, f) for f in _FIELDS}
        item["rest"] = dict(getattr(c, "_rest", {}))
        item["rfc2109"] = c.rfc2109
        cookies.append(item)
    return json.dumps({"cookies": cookies}, ensure_ascii=False)


def load_cookies(text: str) -> http.cookiejar.CookieJar:
    jar = http.cookiejar.CookieJar()
    try:
        items: list[dict[str, Any]] = json.loads(text)["cookies"]
        for item in items:
            jar.set_cookie(
                http.cookiejar.Cookie(
                    **{
                        **{f: item[f] for f in _FIELDS},
                        "rest": item.get("rest", {}),
                        "rfc2109": item.get("rfc2109", False),
                    }
                )
            )
    except (ValueError, KeyError, TypeError) as exc:
        raise TronClassError("the stored session is unreadable; run `tronclass login`") from exc
    return jar


def _security(args: list[str], *, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["/usr/bin/security", *args], input=stdin, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise TronClassError(f"cannot run the macOS `security` tool: {exc}") from None


# --- generic Keychain items (base64 text) ---------------------------------------------


def _put(key: str, text: str, what: str) -> None:
    secret = base64.b64encode(text.encode()).decode()
    # `security -i` reads the command from stdin, so the secret never appears in argv / `ps`.
    # Base64 and checked keys have no spaces or quotes, so they need no escaping.
    line = f"add-generic-password -U -s {SERVICE} -a {key} -l {SERVICE} -w {secret}\n"
    _security(["-i"], stdin=line)
    # `security -i` exits 0 even when its command fails: read back to confirm.
    if _read(key, what) != secret:
        raise TronClassError(f"could not save the {what} to the Keychain")


def _read(key: str, what: str) -> str | None:
    proc = _security(["find-generic-password", "-s", SERVICE, "-a", key, "-w"])
    if proc.returncode == _NOT_FOUND:
        return None
    if proc.returncode != 0:
        raise TronClassError(f"could not read the {what} from the Keychain")
    return proc.stdout.strip()


def _get(key: str, what: str) -> str | None:
    secret = _read(key, what)
    if secret is None:
        return None
    try:
        return base64.b64decode(secret, validate=True).decode()
    except ValueError as exc:
        raise TronClassError(f"the stored {what} is unreadable") from exc


def _exists(key: str) -> bool:
    """Whether an item exists, without reading its secret."""
    proc = _security(["find-generic-password", "-s", SERVICE, "-a", key])
    if proc.returncode == _NOT_FOUND:
        return False
    if proc.returncode != 0:
        raise TronClassError("could not query the Keychain")
    return True


def _remove(key: str, what: str) -> bool:
    proc = _security(["delete-generic-password", "-s", SERVICE, "-a", key])
    if proc.returncode == _NOT_FOUND:
        return False
    if proc.returncode != 0:
        raise TronClassError(f"could not delete the {what} from the Keychain")
    return True


# --- sessions --------------------------------------------------------------------------


def save(jar: http.cookiejar.CookieJar, label: str | None = None) -> None:
    _put(_session_key(label), dump_cookies(jar), "session")


def load(label: str | None = None) -> http.cookiejar.CookieJar | None:
    try:
        text = _get(_session_key(label), "session")
    except TronClassError as exc:
        raise TronClassError(f"{exc}; run `tronclass login`") from exc
    return None if text is None else load_cookies(text)


def has_session(label: str | None = None) -> bool:
    return _exists(_session_key(label))


def delete(label: str | None = None) -> bool:
    """Remove a stored session. Returns False if there was none."""
    return _remove(_session_key(label), "session")


# --- saved logins (never printed) ------------------------------------------------------


def save_login(label: str, username: str, password: str) -> None:
    _put(_login_key(label), json.dumps({"username": username, "password": password}), "login")


def load_login(label: str) -> tuple[str, str] | None:
    text = _get(_login_key(label), "login")
    if text is None:
        return None
    try:
        data = json.loads(text)
        return str(data["username"]), str(data["password"])
    except (ValueError, KeyError, TypeError) as exc:
        raise TronClassError(f"the saved login for {label} is unreadable") from exc


def has_login(label: str) -> bool:
    return _exists(_login_key(label))


def delete_login(label: str) -> bool:
    return _remove(_login_key(label), "login")


# --- account index (labels and names; no secrets) --------------------------------------


def load_index() -> dict[str, Any]:
    text = _get(INDEX, "account list")
    empty: dict[str, Any] = {"active": None, "accounts": {}}
    if text is None:
        return empty
    try:
        data = json.loads(text)
        accounts = data.get("accounts", {})
        if not isinstance(accounts, dict):
            raise TypeError
        active = data.get("active")
        return {"active": active if active in accounts else None, "accounts": accounts}
    except (ValueError, TypeError, AttributeError) as exc:
        raise TronClassError("the stored account list is unreadable") from exc


def save_index(index: dict[str, Any]) -> None:
    _put(INDEX, json.dumps(index, ensure_ascii=False), "account list")
