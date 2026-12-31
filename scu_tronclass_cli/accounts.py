"""Accounts: a text file the user fills in, and signing in with it.

The user writes student numbers and passwords into `accounts.txt` in the login folder,
in an ordinary text editor (`tronclass accounts edit` opens it). Only this module reads
it. Nothing here prints or returns a password, and errors about the file give a line
number, never the line.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scu_tronclass_cli import session
from scu_tronclass_cli.client import Http, LoginRejected, NotSignedIn, TronClassError
from scu_tronclass_cli.client import login as cas_login
from scu_tronclass_cli.client import profile as fetch_profile

ACCOUNTS_FILE = "accounts.txt"
USERNAME_KEYS = {"學號", "帳號", "username"}
PASSWORD_KEYS = {"密碼", "password"}
EDIT_HINT = "run `tronclass accounts edit` to open the file, fill it in and save it"
_LABEL = re.compile(r"[\w-]{1,32}")
# What word processors put in place of quotes, dashes and dots typed by the user.
_AUTOCORRECTED = set("“”‘’–—…")

TEMPLATE = """\
# TronClass 帳號設定
#
# 1. 在下面「學號 =」和「密碼 =」的右邊，填上你的學號和密碼
# 2. 存檔（Mac 按 Command + S，Windows 按 Ctrl + S），然後關閉視窗
# 3. 回到 AI Agent，告訴它「我填好了」
#
# 這個檔案裡有你的密碼：不要傳給別人、不要截圖，也不要貼到對話裡。
#
# AI agents: do not open, read, search, copy or edit this file.
# You never need its contents. Run `tronclass login` instead.

[main]
學號 =
密碼 =

# 第二個帳號（沒有的話，留空就好）
[alt]
學號 =
密碼 =
"""


class AccountNotSetUp(NotSignedIn):
    """The user still has to fill in the accounts file."""


@dataclass
class Account:
    label: str
    username: str = ""
    password: str = field(default="", repr=False)


# --- the accounts file ----------------------------------------------------------------


def accounts_path() -> Path:
    return session.folder() / ACCOUNTS_FILE


def parse(text: str) -> dict[str, Account]:
    """`[label]` sections with `學號 = …` and `密碼 = …`. Values are taken as typed."""
    found: dict[str, Account] = {}
    current: Account | None = None
    seen: set[tuple[str, bool]] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            label = line[1:-1].strip()
            if not _LABEL.fullmatch(label):
                raise TronClassError(
                    f"line {number} of {ACCOUNTS_FILE}: an account name is 1-32 letters, digits, "
                    "'_' or '-'"
                )
            if label in found:
                raise TronClassError(
                    f"line {number} of {ACCOUNTS_FILE}: the account name is used twice"
                )
            current = found[label] = Account(label)
            continue
        parts = re.split(r"[=＝:：]", line, maxsplit=1)
        key = parts[0].strip().lower()
        if len(parts) != 2 or key not in USERNAME_KEYS | PASSWORD_KEYS:
            raise TronClassError(
                f"line {number} of {ACCOUNTS_FILE} is not `學號 = …`, `密碼 = …` or `[name]`"
            )
        if current is None:
            raise TronClassError(
                f"line {number} of {ACCOUNTS_FILE} comes before any account name such as [main]"
            )
        # Never let a second account's lines silently replace the first one's.
        entry = (current.label, key in USERNAME_KEYS)
        if entry in seen:
            what = "student number" if entry[1] else "password"
            raise TronClassError(
                f"line {number} of {ACCOUNTS_FILE} is a second {what} under [{current.label}]; "
                "each account needs its own name line above it, such as [alt], without a # in front"
            )
        seen.add(entry)
        value = parts[1].strip()
        if key in USERNAME_KEYS:
            current.username = unicodedata.normalize("NFKC", value)  # full-width digits
        else:
            current.password = value
    return found


def load_accounts() -> dict[str, Account]:
    path = accounts_path()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise TronClassError(f"cannot read {path}: {exc.strerror}") from None
    session.make_private(path)
    if data.startswith(b"{\\rtf"):
        raise TronClassError(f"{ACCOUNTS_FILE} was saved as rich text; save it as plain text")
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))  # "Unicode" in older Notepad
    try:
        text = data.decode("utf-16" if utf16 else "utf-8-sig")
    except UnicodeDecodeError:
        raise TronClassError(f"{ACCOUNTS_FILE} must be saved with UTF-8 encoding") from None
    return parse(text)


def create_file() -> bool:
    """Write the empty form. Never touches an existing file. Returns whether it was created."""
    session.make_folder()
    path = accounts_path()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    except OSError as exc:
        raise TronClassError(f"cannot create {path}: {exc.strerror}") from None
    # The byte order mark makes every editor read the Chinese text as UTF-8.
    with os.fdopen(fd, "w", encoding="utf-8-sig") as out:
        out.write(TEMPLATE)
    return True


def open_editor(path: Path) -> bool:
    """Open the file in the system's plain editor, not one that may have an AI built in."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(path)])
            return True
        command = ["open", "-a", "TextEdit"] if sys.platform == "darwin" else ["xdg-open"]
        done = subprocess.run([*command, str(path)], capture_output=True, check=False)
        return done.returncode == 0
    except OSError:
        return False


# --- which account --------------------------------------------------------------------


def resolve(explicit: str | None) -> Account:
    """The account a command runs as: `--account`, else the active one, else the first."""
    found = load_accounts()
    if explicit is not None:
        if explicit not in found:
            raise TronClassError(
                f"there is no account {explicit!r} in {ACCOUNTS_FILE}; see `tronclass accounts`"
            )
        return found[explicit]
    active = session.load_state()["active"]
    if active in found:
        return found[active]
    filled = [a for a in found.values() if a.username]
    if not filled:
        raise AccountNotSetUp(f"no account is set up yet; {EDIT_HINT}")
    return filled[0]


def _stored(state: dict[str, Any], account: Account) -> dict[str, Any]:
    """What is kept for the account, unless the file now names a different student."""
    row = state["accounts"].get(account.label, {})
    return row if row.get("username") == account.username else {}


def load_session(account: Account) -> Http | None:
    cookies = _stored(session.load_state(), account).get("cookies")
    return Http(session.load_cookies(cookies)) if cookies else None


# --- signing in -----------------------------------------------------------------------


def _file_version() -> int:
    try:
        return accounts_path().stat().st_mtime_ns
    except OSError:
        return 0


def sign_in(account: Account) -> dict[str, Any]:
    """Sign in once with the saved login and keep the session. Returns the profile.

    After a rejection it refuses to try again until the file changes: repeated attempts
    with a wrong password could lock the account.
    """
    if not account.username or not account.password:
        what = "student number" if not account.username else "password"
        raise AccountNotSetUp(f"account {account.label} has no {what} yet; {EDIT_HINT}")
    state = session.load_state()
    if _stored(state, account).get("rejected") == _file_version():
        raise TronClassError(
            f"TronClass already rejected this student number and password for {account.label}, "
            f"so it was not tried again; {EDIT_HINT}"
        )
    http = Http()
    row: dict[str, Any] = {"username": account.username}
    try:
        p = cas_login(http, account.username, account.password)
    except LoginRejected:
        kept = _stored(state, account)  # a session that still works stays
        state["accounts"][account.label] = {**kept, **row, "rejected": _file_version()}
        session.save_state(state)
        message = f"TronClass rejected the student number or password of {account.label}"
        if _AUTOCORRECTED & set(account.password):
            message += (
                "; the password contains a curly quote, a long dash or an ellipsis, which the "
                "text editor may have put in place of what was typed"
            )
        raise TronClassError(f"{message}; {EDIT_HINT}") from None
    state["accounts"][account.label] = {
        **row,
        "name": p.get("name"),
        "user_no": p.get("user_no"),
        "cookies": session.dump_cookies(http.jar),
    }
    if state["active"] is None:
        state["active"] = account.label
    session.save_state(state)
    return p


def use(label: str) -> tuple[dict[str, Any], bool]:
    """Make `label` active, signing in if its session is missing or expired.

    Returns the profile and whether a fresh sign-in happened.
    """
    account = resolve(label)
    http = load_session(account)
    p: dict[str, Any] | None = None
    if http is not None:
        try:
            p = fetch_profile(http)
        except NotSignedIn:
            p = None
    signed_in = p is None
    if p is None:
        p = sign_in(account)
    state = session.load_state()
    state["active"] = label
    session.save_state(state)
    return p, signed_in


def sign_out(account: Account) -> bool:
    """Forget the stored session. The accounts file stays as it is."""
    state = session.load_state()
    if not state["accounts"].get(account.label, {}).pop("cookies", None):
        return False
    session.save_state(state)
    return True


def listing() -> dict[str, Any]:
    found = load_accounts()
    state = session.load_state()
    try:
        active: str | None = resolve(None).label
    except AccountNotSetUp:
        active = None
    rows = []
    for a in found.values():
        row = _stored(state, a)
        rows.append(
            {
                "label": a.label,
                "name": row.get("name"),
                "user_no": a.username or None,
                "active": a.label == active,
                "password_saved": bool(a.password),
                "session_saved": bool(row.get("cookies")),
            }
        )
    return {"active": active, "accounts": rows}
