"""Read-only TronClass calls and the normalised shapes `--json` prints.

Every function here sends `GET` only, and none of them calls an endpoint known to
mark something read. Site text is passed
through unchanged apart from HTML being turned into plain text.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any

from scu_tronclass_cli.client import Http, TronClassError, get_json, profile

MAX_WORKERS = 4  # small, so a command never hammers the site
PAGE_SIZE = 100  # verified on /api/courses/<id>/homework-activities


def parallel[T](calls: list[Callable[[], T]]) -> list[T]:
    """Run a few independent GETs at once; results in the order given."""
    if len(calls) <= 1:
        return [c() for c in calls]
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(calls))) as pool:
        futures = [pool.submit(c) for c in calls]
        return [f.result() for f in futures]


# --- HTML to text -----------------------------------------------------------------------

_BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table"}


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK and tag != "li":  # the next <li> starts its own line
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    parser = _TextParser()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [line.rstrip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# --- normalisers (pure; tested against redacted fixtures) ---------------------------------


def _code(obj: Any) -> str | None:
    return obj.get("code") if isinstance(obj, dict) else None


def norm_course(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": c.get("id"),
        "name": c.get("name"),
        "code": c.get("course_code"),
        "semester": _code(c.get("semester")),
        "credit": c.get("credit"),
        "instructors": [i.get("name") for i in c.get("instructors") or [] if i.get("name")],
        "start_date": c.get("start_date"),
        "end_date": c.get("end_date"),
    }


def current_semester(courses: list[dict[str, Any]], today: dt.date) -> str | None:
    """The semester running today; between semesters, the most recent one."""
    dated = [c for c in courses if c["semester"] and c["start_date"] and c["end_date"]]
    day = today.isoformat()
    running = [c for c in dated if c["start_date"] <= day <= c["end_date"]]
    pool = running or [c for c in dated if c["start_date"] <= day] or dated
    if not pool:
        return None
    return max(pool, key=lambda c: c["start_date"])["semester"]


def norm_todo(t: dict[str, Any]) -> dict[str, Any]:
    out = {
        "type": t.get("type"),
        "id": t.get("id"),
        "title": t.get("title"),
        "course_id": t.get("course_id") or None,
        "course_name": t.get("course_name") or None,
        "start_time": t.get("start_time"),
        "end_time": t.get("end_time"),
        "submitted": None,  # filled in for homework from the course homework list
    }
    if t.get("survey_url"):
        out["url"] = t["survey_url"]
    return out


def norm_homework_row(h: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": h.get("id"),
        "title": h.get("title"),
        "end_time": h.get("end_time") or h.get("deadline"),
        "is_closed": h.get("is_closed"),
        "submitted": h.get("submitted"),
        "submit_count": h.get("user_submit_count"),
        "score": h.get("score"),
        "score_published": h.get("score_published"),
    }


def _files(uploads: Any) -> list[dict[str, Any]]:
    return [
        {"id": u.get("id"), "name": u.get("name"), "size": u.get("size")}
        for u in uploads or []
        if isinstance(u, dict)
    ]


def norm_bulletin(
    b: dict[str, Any], *, scope: str, course_id: int | None, course_name: str | None
) -> dict[str, Any]:
    author = b.get("created_by") or {}
    return {
        "scope": scope,  # "course" or "school"
        "id": b.get("id"),
        "course_id": course_id,
        "course_name": course_name,
        "title": b.get("title"),
        "author": author.get("name"),
        "created_at": b.get("created_at"),
        "updated_at": b.get("updated_at"),
        "text": html_to_text(b.get("content")),
        "attachments": _files(b.get("uploads")),
    }


def norm_submission(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": s.get("id"),
        "submitted_at": s.get("submitted_at"),
        "is_draft": s.get("is_draft"),
        "is_latest": s.get("is_latest_version"),
        "can_retract": s.get("can_retract"),
        "is_redo": bool(s.get("is_redo")),  # sent back by the teacher
        "submit_by_instructor": bool(s.get("submit_by_instructor")),
        "files": _files(s.get("uploads")),
        "comment": s.get("comment") or None,
        "score": s.get("score"),
        "final_score": s.get("final_score"),
        "instructor_comment": html_to_text(s.get("instructor_comment")) or None,
    }


def _group(a: dict[str, Any], submissions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The user's group in a group homework. Its name is known only once it has submitted."""
    if not a.get("submit_by_group") or not a.get("group_id"):
        return None
    names = [g.get("name") for s in submissions if isinstance(g := s.get("group"), dict)]
    return {
        "id": a["group_id"],
        "name": names[0] if names else None,
        "group_set": a.get("group_set_name"),
    }


def norm_homework(
    a: dict[str, Any], *, course_name: str | None, submissions: list[dict[str, Any]]
) -> dict[str, Any]:
    data = a.get("data") or {}
    subs = [norm_submission(s) for s in submissions]
    subs.sort(key=lambda s: s["submitted_at"] or "", reverse=True)
    return {
        "id": a.get("id"),
        "title": a.get("title"),
        "course_id": a.get("course_id"),
        "course_name": course_name,
        "start_time": a.get("start_time"),
        "end_time": a.get("end_time"),
        "is_closed": a.get("is_closed"),
        "resubmit_open": a.get("is_resubmit_open"),
        "submit_limit": data.get("submit_times"),  # None = unlimited
        "allow_retract": data.get("allow_retract"),
        "homework_type": data.get("homework_type"),
        "mode": data.get("mode") or "normal",
        "in_progress": a.get("is_in_progress"),
        "submit_by_group": a.get("submit_by_group"),
        "group": _group(a, submissions),
        # Draft ids in the server's order; the site submits over the first one.
        "draft_ids": [s.get("id") for s in submissions if s.get("is_draft")],
        "description": html_to_text(data.get("description")),
        "attachments": _files(a.get("uploads")),
        "submitted": any(not s["is_draft"] for s in subs),
        "submissions": subs,
    }


def _due_key(item: dict[str, Any]) -> tuple[int, str]:
    end = item.get("end_time")
    return (0, end) if end else (1, "")


# --- fetchers ---------------------------------------------------------------------------


def fetch_courses(http: Http) -> list[dict[str, Any]]:
    data = get_json(http, "/api/my-courses")
    return [norm_course(c) for c in data.get("courses", [])]


def fetch_course_homework(http: Http, course_id: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        data = get_json(
            http,
            f"/api/courses/{int(course_id)}/homework-activities?page={page}&page_size={PAGE_SIZE}",
        )
        rows += [norm_homework_row(h) for h in data.get("homework_activities", [])]
        if page >= int(data.get("pages") or 1):
            return rows
        page += 1


def fetch_todos(http: Http) -> list[dict[str, Any]]:
    """`/api/todos`, plus `submitted` for homework from each course's homework list."""
    data = get_json(http, "/api/todos?no-intercept=true")
    todos = [norm_todo(t) for t in data.get("todo_list", [])]
    course_ids = sorted(
        {t["course_id"] for t in todos if t["type"] == "homework" and t["course_id"]}
    )
    lists = parallel([lambda cid=cid: fetch_course_homework(http, cid) for cid in course_ids])
    submitted = {h["id"]: h["submitted"] for rows in lists for h in rows}
    for t in todos:
        if t["type"] == "homework":
            t["submitted"] = submitted.get(t["id"])
    todos.sort(key=_due_key)
    return todos


def fetch_course_bulletins(http: Http, course: dict[str, Any]) -> list[dict[str, Any]]:
    data = get_json(http, f"/api/courses/{int(course['id'])}/bulletins")
    return [
        norm_bulletin(b, scope="course", course_id=course["id"], course_name=course["name"])
        for b in data.get("bulletins", [])
    ]


def fetch_school_bulletins(http: Http, *, page_size: int = 10) -> list[dict[str, Any]]:
    # `conditions` is required: without it the server answers 500 (verified).
    data = get_json(
        http, f"/api/org-bulletin/bulletins?page=1&page_size={int(page_size)}&conditions=%7B%7D"
    )
    return [
        norm_bulletin(b, scope="school", course_id=None, course_name=None)
        for b in data.get("bulletins", [])
    ]


def newest_first(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda b: b.get("created_at") or "", reverse=True)


def fetch_homework(http: Http, activity_id: int) -> dict[str, Any]:
    activity_id = int(activity_id)
    activity, me, courses = parallel(
        [
            lambda: get_json(http, f"/api/activities/{activity_id}"),
            lambda: profile(http),
            lambda: fetch_courses(http),
        ]
    )
    if activity.get("type") != "homework":
        raise TronClassError(f"activity {activity_id} is a {activity.get('type')!r}, not homework")
    # A group shares its submissions; the per-student list can miss them, so ask for the group's.
    if activity.get("submit_by_group") and activity.get("group_id"):
        owner = f"groups/{int(activity['group_id'])}"
    else:
        owner = f"students/{int(me['id'])}"
    subs = get_json(http, f"/api/activities/{activity_id}/{owner}/submission_list")
    names = {c["id"]: c["name"] for c in courses}
    return norm_homework(
        activity, course_name=names.get(activity.get("course_id")), submissions=subs.get("list", [])
    )
