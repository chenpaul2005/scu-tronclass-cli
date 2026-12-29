"""Named accounts: save a login once, then switch between accounts without seeing it.

The user saves an account with `tronclass accounts add LABEL` (hidden password prompt).
`tronclass accounts use LABEL` makes it active; if its session has expired and the
login is saved, it signs in again with that login. Nothing here prints or returns
the student number's password.
"""

from __future__ import annotations

from typing import Any

from scu_tronclass_cli import session
from scu_tronclass_cli.client import Http, LoginRejected, NotSignedIn, TronClassError
from scu_tronclass_cli.client import login as cas_login
from scu_tronclass_cli.client import profile as fetch_profile


def resolve(explicit: str | None) -> str | None:
    """The account a command runs as: `--account`, else the active one, else None (unnamed)."""
    index = session.load_index()
    if explicit is not None:
        session.check_label(explicit)
        if explicit not in index["accounts"]:
            raise TronClassError(f"no saved account {explicit!r}; see `tronclass accounts`")
        return explicit
    if index["active"] is None and index["accounts"]:
        raise NotSignedIn("no active account; run `tronclass accounts use LABEL`")
    return index["active"]


def _remember(index: dict[str, Any], label: str, p: dict[str, Any]) -> None:
    index["accounts"][label] = {"name": p.get("name"), "user_no": p.get("user_no")}


def register(label: str, p: dict[str, Any]) -> bool:
    """Record the account in the index; it becomes active if none is. Returns that."""
    index = session.load_index()
    _remember(index, label, p)
    became_active = index["active"] is None
    if became_active:
        index["active"] = label
    session.save_index(index)
    return became_active


def add(label: str, username: str, password: str) -> tuple[dict[str, Any], bool]:
    """Sign in, then save the login and session under `label`. Returns profile, became_active."""
    session.check_label(label)
    http = Http()
    p = cas_login(http, username, password)
    session.save_login(label, username, password)
    session.save(http.jar, label)
    return p, register(label, p)


def use(label: str) -> tuple[dict[str, Any], bool]:
    """Make `label` active, signing in again with its saved login if the session expired.

    Returns the profile and whether a fresh sign-in happened. Tries the saved login at
    most once, so a changed password cannot lock the account through repeated attempts.
    """
    session.check_label(label)
    index = session.load_index()
    if label not in index["accounts"]:
        raise TronClassError(f"no saved account {label!r}; see `tronclass accounts`")
    p: dict[str, Any] | None = None
    jar = session.load(label)
    if jar is not None:
        try:
            p = fetch_profile(Http(jar))
        except NotSignedIn:
            p = None
    signed_in = False
    if p is None:
        login = session.load_login(label)
        if login is None:
            raise NotSignedIn(
                f"account {label} has no valid session and no saved login; "
                f"run `tronclass accounts add {label}`"
            )
        http = Http()
        try:
            p = cas_login(http, *login)
        except LoginRejected:
            raise TronClassError(
                f"TronClass rejected the saved login for {label}; "
                f"run `tronclass accounts add {label}` to save it again"
            ) from None
        session.save(http.jar, label)
        signed_in = True
    _remember(index, label, p)
    index["active"] = label
    session.save_index(index)
    return p, signed_in


def listing() -> dict[str, Any]:
    index = session.load_index()
    rows = [
        {
            "label": label,
            "name": info.get("name"),
            "user_no": info.get("user_no"),
            "active": label == index["active"],
            "login_saved": session.has_login(label),
            "session_saved": session.has_session(label),
        }
        for label, info in sorted(index["accounts"].items())
    ]
    return {"active": index["active"], "accounts": rows}


def remove(label: str) -> bool:
    """Forget the account: its saved login, its session and its index entry."""
    session.check_label(label)
    index = session.load_index()
    known = index["accounts"].pop(label, None) is not None
    removed = session.delete_login(label)
    removed = session.delete(label) or removed
    if known:
        if index["active"] == label:
            index["active"] = None
        session.save_index(index)
    return known or removed
