"""Withdraw (撤回) a submission. A write: preview first.

`PUT /api/submissions/<id>/retract` with no body, as the homework page sends it. The
submission becomes a draft the teacher cannot see, replacing any draft already there.
The page offers it under the same conditions checked here. The command never retries.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from scu_tronclass_cli import api, fmt
from scu_tronclass_cli.client import BASE_URL, EXPIRED, Http, NotSignedIn, Response, TronClassError
from scu_tronclass_cli.upload import error_detail

NOT_RETRACTABLE = 40001  # the code the page treats as "can no longer be withdrawn"


@dataclass
class RetractPlan:
    homework: dict[str, Any]
    submission: dict[str, Any]

    @property
    def others(self) -> int:
        """Submissions that stay handed in."""
        return sum(
            1
            for s in self.homework["submissions"]
            if not s["is_draft"] and s["id"] != self.submission["id"]
        )


def plan_retract(http: Http, activity_id: int, submission_id: int | None = None) -> RetractPlan:
    """Check everything that can be checked with GET requests. Sends nothing."""
    hw = api.fetch_homework(http, activity_id)
    title = f"{hw['title']} [{hw['id']}]"
    handed_in = [s for s in hw["submissions"] if not s["is_draft"]]
    if not handed_in:
        raise TronClassError(f"{title} has no submission to withdraw")
    if submission_id is None:
        chosen = next((s for s in handed_in if s["is_latest"]), handed_in[0])
    else:
        found = [s for s in handed_in if s["id"] == submission_id]
        if not found:
            raise TronClassError(f"{submission_id} is not a submission you handed in for {title}")
        chosen = found[0]
    end = fmt.parse_time(hw["end_time"])
    if hw["is_closed"] or (end is not None and end <= fmt.now()):
        raise TronClassError(
            f"{title} is closed, so you could not hand it in again; nothing was withdrawn"
        )
    if not hw["allow_retract"]:
        raise TronClassError(f"the teacher does not allow withdrawing {title}")
    if not chosen["can_retract"] or chosen["is_redo"] or chosen["submit_by_instructor"]:
        raise TronClassError(
            f"submission {chosen['id']} of {title} can no longer be withdrawn "
            "(for example, because it was already graded)"
        )
    return RetractPlan(homework=hw, submission=chosen)


def _error_code(resp: Response) -> Any:
    try:
        data = json.loads(resp.body)
    except ValueError:
        return None
    return data.get("code") if isinstance(data, dict) else None


def apply_retract(http: Http, plan: RetractPlan) -> dict[str, Any]:
    activity_id, submission_id = int(plan.homework["id"]), int(plan.submission["id"])
    check = f"Check with `tronclass homework {activity_id}` before trying again"
    unsure = f"; it may or may not have been withdrawn. {check}"
    try:
        resp = http.request("PUT", f"{BASE_URL}/api/submissions/{submission_id}/retract", body=b"")
    except TronClassError as exc:
        raise TronClassError(f"{exc}{unsure}") from None
    if resp.status == 401:
        raise NotSignedIn(EXPIRED)
    if _error_code(resp) == NOT_RETRACTABLE:
        raise TronClassError(f"submission {submission_id} can no longer be withdrawn")
    if not 200 <= resp.status < 300:
        detail = error_detail(resp)
        if 400 <= resp.status < 500:
            raise TronClassError(f"TronClass refused to withdraw it (HTTP {resp.status}){detail}")
        raise TronClassError(f"TronClass answered HTTP {resp.status}{detail}{unsure}")
    try:
        after = api.fetch_homework(http, activity_id)
    except TronClassError as exc:
        raise TronClassError(
            f"TronClass accepted the withdrawal, but checking it failed: {exc}. {check}"
        ) from None
    left = [s for s in after["submissions"] if not s["is_draft"]]
    return {
        "activity_id": activity_id,
        "submission_id": submission_id,
        "confirmed": all(s["id"] != submission_id for s in left),
        "still_submitted": len(left),
        "draft_ids": after["draft_ids"],
    }
