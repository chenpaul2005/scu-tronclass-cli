"""Download an attachment: `GET /api/uploads/<id>/blob`, then the signed media link.

TronClass answers the blob request with a redirect to the school's media host
(`tcmedia.scu.edu.tw`) carrying a signed, time-limited token. That second request
is sent without the TronClass cookies. The file is written to a temporary name in
the target folder and only then given its final name, so an existing file is never
overwritten unless asked and a failed download leaves nothing half-written.
"""

from __future__ import annotations

import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any

from scu_tronclass_cli.client import (
    BASE_URL,
    HOST,
    TIMEOUT_SECONDS,
    USER_AGENT,
    Http,
    NoRedirect,
    NotSignedIn,
    TronClassError,
    safe_url,
)

MEDIA_HOSTS = {"tcmedia.scu.edu.tw"}
CHUNK = 64 * 1024
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)  # Windows devices


@dataclass
class Saved:
    path: Path
    name: str
    bytes: int


def safe_name(name: str | None, upload_id: int) -> str:
    """A plain file name: no folders, no hidden or empty names, no control characters."""
    base = PurePosixPath((name or "").replace("\\", "/")).name
    base = "".join(ch for ch in base if ch.isprintable())
    base = re.sub(r'[<>:"|?*]', "_", base).strip().rstrip(".")  # not allowed on Windows
    if not base or base.startswith(".") or _RESERVED.fullmatch(base):
        return f"upload-{upload_id}"
    return base


def blob_location(http: Http, upload_id: int) -> tuple[str, str | None]:
    """Ask TronClass where the file is; returns the media URL and the name it gives."""
    resp = http.get(f"{BASE_URL}/api/uploads/{int(upload_id)}/blob", accept="*/*")
    if resp.status == 401:
        raise NotSignedIn("not signed in or the session has expired; run `tronclass login`")
    if resp.status == 404:
        raise TronClassError(f"upload {upload_id} was not found (HTTP 404); check the id")
    if resp.status == 403:
        raise TronClassError(f"TronClass refused the download of upload {upload_id} (HTTP 403)")
    location = resp.header("Location")
    if resp.status not in (301, 302, 303, 307, 308) or not location:
        raise TronClassError(
            f"expected a redirect to the media host for upload {upload_id}, got HTTP {resp.status}"
        )
    url = urllib.parse.urljoin(f"{BASE_URL}/", location)
    parts = urllib.parse.urlsplit(url)
    if parts.hostname == HOST and parts.path.startswith("/cas/"):
        raise NotSignedIn("not signed in or the session has expired; run `tronclass login`")
    if parts.scheme != "https" or parts.hostname not in MEDIA_HOSTS:
        raise TronClassError(f"refusing to download from an unexpected host: {safe_url(url)}")
    names = urllib.parse.parse_qs(parts.query).get("name")
    return url, names[0] if names else None


def open_media(url: str) -> Any:
    """Plain HTTPS request: no cookie jar, redirects not followed."""
    opener = urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        return opener.open(req, timeout=TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise TronClassError(
            f"the media host answered HTTP {exc.code} for {safe_url(url)}; "
            "the signed link may have expired, try again"
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise TronClassError(f"cannot reach {safe_url(url)}: {reason}") from None


def download(
    http: Http,
    upload_id: int,
    folder: Path,
    *,
    name: str | None = None,
    force: bool = False,
    opener: Callable[[str], Any] = open_media,
) -> Saved:
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise TronClassError(f"folder does not exist: {folder}")
    url, site_name = blob_location(http, upload_id)
    final_name = safe_name(name or site_name, upload_id)
    target = folder / final_name
    if target.exists() and not force:
        raise TronClassError(f"{target} already exists; pass --force to replace it")

    fd, tmp_name = tempfile.mkstemp(prefix=".tronclass-", suffix=".part", dir=folder)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, opener(url) as resp:
            written = _copy(resp, out)
            expected = resp.headers.get("Content-Length")
        if expected is not None and expected.isdigit() and int(expected) != written:
            raise TronClassError(
                f"download incomplete: got {written} of {expected} bytes; nothing was saved"
            )
        os.chmod(tmp, 0o644)
        if force:
            os.replace(tmp, target)
        else:
            # link() fails if the name was taken meanwhile, so nothing is overwritten.
            try:
                os.link(tmp, target)
            except FileExistsError:
                raise TronClassError(
                    f"{target} already exists; pass --force to replace it"
                ) from None
            tmp.unlink()
    finally:
        if tmp.exists():
            tmp.unlink()
    return Saved(path=target, name=final_name, bytes=written)


def _copy(src: IO[bytes], dst: IO[bytes]) -> int:
    total = 0
    while chunk := src.read(CHUNK):
        dst.write(chunk)
        total += len(chunk)
    return total
