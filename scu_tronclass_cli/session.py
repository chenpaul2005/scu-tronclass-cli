"""Sessions on disk: TronClass cookies per account and which account is active.

Written by the CLI to `sessions.json` in the login folder. A session is as good as a
password until it expires, so the file is private to the user and never printed.
"""

from __future__ import annotations

import contextlib
import http.cookiejar
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from scu_tronclass_cli.client import TronClassError

FOLDER_ENV = "TRONCLASS_HOME"  # another folder, for tests
FOLDER_NAME = "TronClass-Login"
SESSIONS_FILE = "sessions.json"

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


def folder() -> Path:
    custom = os.environ.get(FOLDER_ENV)
    return Path(custom).expanduser() if custom else Path.home() / FOLDER_NAME


def make_folder() -> Path:
    path = folder()
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        make_private(path, 0o700)
    except OSError as exc:
        raise TronClassError(f"cannot create {path}: {exc.strerror}") from None
    return path


def make_private(path: Path, mode: int = 0o600) -> None:
    """Owner only. On Windows the user's profile folder is already private to the user."""
    if os.name == "posix":
        with contextlib.suppress(OSError):
            path.chmod(mode)


def dump_cookies(jar: http.cookiejar.CookieJar) -> list[dict[str, Any]]:
    cookies = []
    for c in jar:
        item = {f: getattr(c, f) for f in _FIELDS}
        item["rest"] = dict(getattr(c, "_rest", {}))
        item["rfc2109"] = c.rfc2109
        cookies.append(item)
    return cookies


def load_cookies(items: Any) -> http.cookiejar.CookieJar:
    jar = http.cookiejar.CookieJar()
    try:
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
    except (KeyError, TypeError, AttributeError) as exc:
        raise TronClassError("the stored session is unreadable; run `tronclass login`") from exc
    return jar


def load_state() -> dict[str, Any]:
    """`{"active": label or None, "accounts": {label: {...}}}`; empty if there is none.

    A damaged file counts as empty: signing in again rebuilds it.
    """
    empty: dict[str, Any] = {"active": None, "accounts": {}}
    try:
        data = json.loads((folder() / SESSIONS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty
    except OSError as exc:
        raise TronClassError(f"cannot read {folder() / SESSIONS_FILE}: {exc.strerror}") from None
    except ValueError:
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
        return empty
    rows = {k: v for k, v in data["accounts"].items() if isinstance(v, dict)}
    return {"active": data.get("active"), "accounts": rows}


def save_state(state: dict[str, Any]) -> None:
    """Replace the file in one step, so a crash cannot leave half of it."""
    path = make_folder() / SESSIONS_FILE
    tmp: Path | None = None
    try:
        # mkstemp creates the file readable by the owner only.
        fd, name = tempfile.mkstemp(prefix=".sessions-", suffix=".tmp", dir=path.parent)
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state, out, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise TronClassError(f"cannot save {path}: {exc.strerror}") from None
