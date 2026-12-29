"""Put a local file into the user's TronClass Resources (個人資源). A write: preview first.

Flow, as the site's own uploader does it:

1. `POST /api/uploads` with the name and size creates an upload record and returns
   `id`, `upload_url`, `storage_type`, `transcoder`.
2. The bytes go to `upload_url`: a raw `PUT` (S3 with the WRPC transcoder, then
   `POST /api/uploads/<id>/callback`) or a multipart `PUT` with a `file` field.
   SCU's storage is `MEDIA` (multipart), verified 2026-11-26.
   QINIU block uploads are not supported; such a record is deleted again.
3. Re-read `/api/user/resources` to confirm the file is there.

This only adds a file to Resources. It does not submit homework.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scu_tronclass_cli.client import (
    BASE_URL,
    EXPIRED,
    HOST,
    USER_AGENT,
    Http,
    NoRedirect,
    NotSignedIn,
    Response,
    TronClassError,
    get_json,
    safe_url,
)

UPLOAD_HOSTS = {HOST, "tcmedia.scu.edu.tw"}
MAX_BYTES = 500 * 1024 * 1024  # local sanity cap; TronClass has its own limits
PUT_TIMEOUT = 300


@dataclass
class UploadPlan:
    path: Path
    name: str
    size: int
    content_type: str
    same_name: list[dict[str, Any]] = field(default_factory=list)


def list_resources(http: Http, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
    data = get_json(
        http,
        f"/api/user/resources?page={int(page)}&page_size={int(page_size)}&conditions=%7B%7D",
    )
    return {
        "page": data.get("page"),
        "pages": data.get("pages"),
        "total": data.get("total"),
        "files": [norm_resource(u) for u in data.get("uploads", [])],
    }


def norm_resource(u: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": u.get("id"),
        "name": u.get("name"),
        "size": u.get("size"),
        "type": u.get("type"),
        "is_folder": u.get("is_folder"),
        "status": u.get("status"),
        "created_at": u.get("created_at"),
        "used_in": u.get("reference_count"),
    }


def plan_upload(http: Http, path: Path) -> UploadPlan:
    """Check the local file and look for a same-named file already in Resources. GET only."""
    path = path.expanduser().resolve()
    if not path.is_file():
        raise TronClassError(f"not a file: {path}")
    size = path.stat().st_size
    if size == 0:
        raise TronClassError(f"{path.name} is empty; TronClass rejects empty files")
    if size > MAX_BYTES:
        raise TronClassError(f"{path.name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    recent = list_resources(http, page=1, page_size=100)["files"]
    same = [f for f in recent if f["name"] == path.name]
    return UploadPlan(
        path=path, name=path.name, size=size, content_type=content_type, same_name=same
    )


def error_detail(resp: Response) -> str:
    try:
        data = json.loads(resp.body)
    except ValueError:
        return ""
    if isinstance(data, dict):
        msg = data.get("message") or data.get("errors") or data.get("error")
        if msg:
            return f": {json.dumps(msg, ensure_ascii=False)[:200]}"
    return ""


def multipart(name: str, content_type: str, payload: bytes) -> tuple[bytes, str]:
    boundary = f"----tronclass-cli-{secrets.token_hex(12)}"
    quoted = name.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{quoted}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + payload + tail, f"multipart/form-data; boundary={boundary}"


def put_media(url: str, body: bytes, content_type: str) -> int:
    """PUT to a non-TronClass upload host: no cookies, no redirects followed."""
    opener = urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(url, data=body, method="PUT")
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Content-Type", content_type)
    try:
        with opener.open(req, timeout=PUT_TIMEOUT) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise TronClassError(f"cannot reach {safe_url(url)}: {reason}") from None


def delete_upload(http: Http, upload_id: int) -> bool:
    """Remove an upload record this command created and could not finish."""
    try:
        resp = http.request("DELETE", f"{BASE_URL}/api/uploads/{int(upload_id)}")
    except TronClassError:
        return False
    return 200 <= resp.status < 300


def apply_upload(
    http: Http, plan: UploadPlan, *, media_put: Callable[[str, bytes, str], int] = put_media
) -> dict[str, Any]:
    payload = plan.path.read_bytes()
    if len(payload) != plan.size:
        raise TronClassError(f"{plan.name} changed since the preview; run the preview again")

    created = http.send_json(
        "POST",
        f"{BASE_URL}/api/uploads",
        {
            "name": plan.name,
            "size": plan.size,
            "parent_type": None,
            "parent_id": 0,
            "is_scorm": False,
            "is_wmpkg": False,
            "source": "",
            "is_marked_attachment": False,
            "embed_material_type": "",
        },
    )
    if created.status == 401:
        raise NotSignedIn(EXPIRED)
    if not 200 <= created.status < 300:
        raise TronClassError(
            f"TronClass refused to create the upload (HTTP {created.status})"
            + error_detail(created)
        )
    rec = created.json()
    upload_id = rec.get("id")
    if not isinstance(upload_id, int):
        raise TronClassError("TronClass created an upload but returned no id; check Resources")

    def fail(message: str) -> TronClassError:
        cleaned = delete_upload(http, upload_id)
        note = (
            "the unfinished upload record was deleted"
            if cleaned
            else (
                f"could not delete the unfinished upload record {upload_id}; "
                "remove it in Resources (個人資源)"
            )
        )
        return TronClassError(f"{message}; {note}")

    url = urllib.parse.urljoin(f"{BASE_URL}/", rec.get("upload_url") or "")
    parts = urllib.parse.urlsplit(url)
    storage, transcoder = rec.get("storage_type"), rec.get("transcoder")
    if parts.scheme != "https" or parts.hostname not in UPLOAD_HOSTS:
        raise fail(f"unexpected upload host {safe_url(url)}")
    if storage == "QINIU":
        raise fail("this site stores files on QINIU, which the CLI does not support yet")

    raw = storage == "S3" and transcoder == "WRPC"
    body, ctype = (
        (payload, plan.content_type) if raw else multipart(plan.name, plan.content_type, payload)
    )
    if parts.hostname == HOST:
        status = http.request("PUT", url, body=body, content_type=ctype, timeout=PUT_TIMEOUT).status
    else:
        status = media_put(url, body, ctype)
    if not 200 <= status < 300:
        raise fail(f"sending the file failed (HTTP {status})")

    if raw:
        cb = http.request("POST", f"{BASE_URL}/api/uploads/{upload_id}/callback")
        if not 200 <= cb.status < 300:
            raise TronClassError(
                f"the file was sent but TronClass's completion step failed (HTTP {cb.status}); "
                f"check upload {upload_id} in Resources before retrying"
            )

    listed = next(
        (f for f in list_resources(http, page=1, page_size=20)["files"] if f["id"] == upload_id),
        None,
    )
    return {
        "id": upload_id,
        "name": plan.name,
        "size": plan.size,
        "storage_type": storage,
        "upload_host": parts.hostname,
        "in_resources": listed is not None,
        "listed_size": listed["size"] if listed else None,
        "status": listed["status"] if listed else None,
    }
