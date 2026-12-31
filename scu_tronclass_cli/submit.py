"""Submit a homework with files in Resources, or local files uploaded first. Preview first.

`POST /api/course/activities/<id>/submissions` (or `PUT` over an existing draft),
exactly as the homework page builds it.
The command never retries a submit: a second call would be a second submission.
Group homework uses the same request; the server files it under the user's group.

With local files (`--file`), every check runs before anything is sent; on `--apply`
the files are uploaded to Resources one by one, then the homework is submitted
once with all ids. If a later step fails, the error names the uploads already made,
so a retry can use `--upload` instead of uploading again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scu_tronclass_cli import api, fmt
from scu_tronclass_cli.client import BASE_URL, EXPIRED, Http, NotSignedIn, TronClassError
from scu_tronclass_cli.upload import (
    UploadPlan,
    apply_upload,
    error_detail,
    list_resources,
    plan_upload,
)

SUPPORTED_MODES = {"normal"}
RESOURCE_PAGES = 20  # at most 20 × 100 Resources files are searched for the ids


@dataclass
class SubmitPlan:
    homework: dict[str, Any]
    files: list[dict[str, Any]]
    method: str  # POST, or PUT over the draft
    draft_id: int | None
    new_files: list[UploadPlan] = field(default_factory=list)  # uploaded on --apply

    @property
    def submitted_before(self) -> int:
        return sum(1 for s in self.homework["submissions"] if not s["is_draft"])


def find_resources(http: Http, upload_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Look the ids up in the user's own Resources, newest first, stopping when all are found."""
    wanted, found = set(upload_ids), {}
    for page in range(1, RESOURCE_PAGES + 1):
        data = list_resources(http, page=page, page_size=100)
        for f in data["files"]:
            if f["id"] in wanted:
                found[f["id"]] = f
        if len(found) == len(wanted) or page >= int(data["pages"] or 1):
            break
    return found


def plan_submit(
    http: Http,
    activity_id: int,
    upload_ids: list[int] | None = None,
    paths: list[Path] | None = None,
) -> SubmitPlan:
    """Check everything that can be checked with GET requests. Sends nothing."""
    upload_ids, paths = list(upload_ids or []), list(paths or [])
    if not upload_ids and not paths:
        raise TronClassError(
            "give at least one --file PATH or --upload ID (see `tronclass resources`)"
        )
    if len(set(upload_ids)) != len(upload_ids):
        raise TronClassError("the same --upload id was given twice")
    resolved = [p.expanduser().resolve() for p in paths]
    if len(set(resolved)) != len(resolved):
        raise TronClassError("the same --file was given twice")
    hw = api.fetch_homework(http, activity_id)
    title = f"{hw['title']} [{hw['id']}]"
    if hw["is_closed"]:
        raise TronClassError(f"{title} is closed for submissions")
    if hw["in_progress"] is False:
        raise TronClassError(f"{title} is not open for submissions yet")
    end = fmt.parse_time(hw["end_time"])
    if end is not None and end <= fmt.now():
        raise TronClassError(f"{title} was due {fmt.when(hw['end_time'])}")
    if hw["submit_by_group"] and hw["group"] is None:
        raise TronClassError(f"{title} is a group homework and you are not in a group yet")
    if hw["mode"] not in SUPPORTED_MODES:
        raise TronClassError(f"{title} uses mode {hw['mode']!r}; the CLI only submits 'normal'")
    if hw["homework_type"] != "file_upload":
        raise TronClassError(
            f"{title} is a {hw['homework_type']!r} homework; the CLI only submits file uploads"
        )
    submitted = sum(1 for s in hw["submissions"] if not s["is_draft"])
    if hw["submit_limit"] is not None and submitted >= int(hw["submit_limit"]):
        raise TronClassError(f"{title} allows {hw['submit_limit']} submissions; all are used")
    if submitted and not hw["resubmit_open"]:
        raise TronClassError(f"{title} is already submitted and does not allow resubmission")

    new_files = [plan_upload(http, p) for p in resolved]
    found = find_resources(http, upload_ids) if upload_ids else {}
    missing = [i for i in upload_ids if i not in found]
    if missing:
        raise TronClassError(
            "not in your Resources: "
            + ", ".join(map(str, missing))
            + " (see `tronclass resources`)"
        )
    files = [found[i] for i in upload_ids]
    for f in files:
        if f["is_folder"]:
            raise TronClassError(f"{f['name']} [{f['id']}] is a folder, not a file")
        if f["status"] != "ready":
            raise TronClassError(f"{f['name']} [{f['id']}] is not ready (status {f['status']!r})")

    draft_id = hw["draft_ids"][0] if hw["draft_ids"] else None
    return SubmitPlan(
        homework=hw,
        files=files,
        method="PUT" if draft_id else "POST",
        draft_id=draft_id,
        new_files=new_files,
    )


def submit_body(plan: SubmitPlan, new_ids: list[Any] | None = None) -> dict[str, Any]:
    """The request body. `new_ids` are the ids of the files uploaded for this submission."""
    body: dict[str, Any] = {
        "comment": "",
        "uploads": [f["id"] for f in plan.files] + list(new_ids or []),
        "slides": [],
        "is_draft": False,
        "mode": plan.homework["mode"],
        "other_resources": [],
        "uploads_in_rich_text": [],
    }
    if plan.draft_id is not None:
        body["submission_id"] = plan.draft_id
    return body


def _with_uploads(exc: TronClassError, uploaded: list[dict[str, Any]]) -> TronClassError:
    if not uploaded:
        return exc
    ids = " ".join(f"--upload {u['id']}" for u in uploaded)
    names = ", ".join(f"{u['name']} [{u['id']}]" for u in uploaded)
    return type(exc)(
        f"{exc}. Already uploaded to Resources: {names}; to retry without uploading again, "
        f"use {ids}"
    )


def apply_submit(
    http: Http,
    plan: SubmitPlan,
    *,
    upload: Callable[[Http, UploadPlan], dict[str, Any]] = apply_upload,
) -> dict[str, Any]:
    uploaded: list[dict[str, Any]] = []
    try:
        for up in plan.new_files:
            result = upload(http, up)
            uploaded.append(result)
            if not result["in_resources"] or result["status"] != "ready":
                raise TronClassError(
                    f"{up.name} was uploaded as {result['id']} but is not listed as ready in "
                    "Resources yet; nothing was submitted"
                )
        result = _submit(http, plan, [u["id"] for u in uploaded])
    except TronClassError as exc:
        raise _with_uploads(exc, uploaded) from None
    result["uploaded"] = uploaded
    return result


def _submit(http: Http, plan: SubmitPlan, new_ids: list[int]) -> dict[str, Any]:
    activity_id = int(plan.homework["id"])
    url = f"{BASE_URL}/api/course/activities/{activity_id}/submissions"
    unsure = (
        f"; it may or may not have been submitted. Check with `tronclass homework {activity_id}` "
        "before trying again"
    )
    try:
        resp = http.send_json(plan.method, url, submit_body(plan, new_ids))
    except TronClassError as exc:
        raise TronClassError(f"{exc}{unsure}") from None
    if resp.status == 401:
        raise NotSignedIn(EXPIRED)
    if not 200 <= resp.status < 300:
        detail = error_detail(resp)
        if resp.status >= 500:
            raise TronClassError(f"TronClass answered HTTP {resp.status}{detail}{unsure}")
        raise TronClassError(f"TronClass refused the submission (HTTP {resp.status}){detail}")
    try:
        reply = resp.json()
    except TronClassError:
        reply = {}
    reply = reply if isinstance(reply, dict) else {}
    sub = reply.get("submission") if isinstance(reply.get("submission"), dict) else {}
    submission_id = sub.get("id")

    # Re-read what the teacher will see.
    try:
        after = api.fetch_homework(http, activity_id)
    except TronClassError as exc:
        raise TronClassError(
            f"TronClass accepted the submission, but checking it failed: {exc}. Do not submit "
            f"again; check with `tronclass homework {activity_id}`"
        ) from None
    wanted = sorted([f["id"] for f in plan.files] + new_ids)
    match = next(
        (
            s
            for s in after["submissions"]
            if not s["is_draft"]
            and (s["id"] == submission_id or submission_id is None)
            and sorted(f["id"] for f in s["files"]) == wanted
        ),
        None,
    )
    return {
        "activity_id": activity_id,
        "submission_id": match["id"] if match else submission_id,
        "method": plan.method,
        "confirmed": match is not None,
        "submitted_at": match["submitted_at"] if match else None,
        "files": match["files"] if match else [],
        "is_latest": match["is_latest"] if match else None,
        "can_retract": match["can_retract"] if match else None,
        "message": reply.get("message"),
    }
