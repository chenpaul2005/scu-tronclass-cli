"""Command-line entry point."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scu_tronclass_cli import __version__, accounts, api, fmt, session
from scu_tronclass_cli.client import BASE_URL, Http, NotSignedIn, TronClassError
from scu_tronclass_cli.client import login as cas_login
from scu_tronclass_cli.client import profile as fetch_profile
from scu_tronclass_cli.download import download
from scu_tronclass_cli.retract import apply_retract, plan_retract
from scu_tronclass_cli.submit import apply_submit, plan_submit, submit_body
from scu_tronclass_cli.upload import apply_upload, list_resources, plan_upload

EXIT_ERROR = 1
EXIT_NOT_SIGNED_IN = 2


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _who(p: dict[str, Any]) -> dict[str, Any]:
    return {"id": p.get("id"), "name": p.get("name"), "user_no": p.get("user_no")}


def _prompt_login(username: str | None, command: str) -> tuple[str, str] | None:
    """Student number and password from the person at the terminal; None if not possible."""
    if not sys.stdin.isatty():
        print(
            f"tronclass {command} needs an interactive terminal for the password prompt.",
            file=sys.stderr,
        )
        return None
    username = username or input("Student number: ").strip()
    password = getpass.getpass("Password (hidden): ")
    if not username or not password:
        print("Student number and password are both required.", file=sys.stderr)
        return None
    return username, password


def _login_label(args: argparse.Namespace) -> str | None:
    """`login` may name a new account with --account; otherwise the active one."""
    if args.account is not None:
        return session.check_label(args.account)
    return accounts.resolve(None)


def cmd_login(args: argparse.Namespace) -> int:
    label = _login_label(args)
    creds = _prompt_login(args.username, "login")
    if creds is None:
        return EXIT_ERROR
    http = Http()
    p = cas_login(http, *creds)
    session.save(http.jar, label)
    if label is not None:
        accounts.register(label, p)
    where = f" for account {label}" if label else ""
    print(
        f"Signed in as {p.get('name')} ({p.get('user_no')}). Session saved to the Keychain{where}."
    )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    label = accounts.resolve(args.account)
    jar = session.load(label)
    if jar is None:
        raise NotSignedIn("no stored session; run `tronclass login`")
    p = fetch_profile(Http(jar))
    if args.json:
        _print_json({"ok": True, "site": BASE_URL, "account": label, "user": _who(p)})
    else:
        where = f" (account {label})" if label else ""
        print(f"OK: signed in to {BASE_URL} as {p.get('name')} ({p.get('user_no')}){where}.")
    return 0


def _http(args: argparse.Namespace) -> Http:
    jar = session.load(accounts.resolve(args.account))
    if jar is None:
        raise NotSignedIn("no stored session; run `tronclass login`")
    return Http(jar)


def cmd_accounts_list(args: argparse.Namespace) -> int:
    data = accounts.listing()
    if args.json:
        _print_json({"ok": True, **data})
        return 0
    if not data["accounts"]:
        print("No saved accounts. Add one with `tronclass accounts add LABEL`.")
        return 0
    print("Saved accounts (* = active):")
    label_w = max(fmt.width(a["label"]) for a in data["accounts"])
    for a in data["accounts"]:
        mark = "*" if a["active"] else " "
        who = f"{a['name'] or '?'} ({a['user_no'] or '?'})"
        login = "login saved" if a["login_saved"] else "session only"
        if not a["session_saved"]:
            login += ", no session"
        print(f"  {mark} {fmt.pad(a['label'], label_w)}  {fmt.pad(who, 24)}  {login}")
    return 0


def cmd_accounts_add(args: argparse.Namespace) -> int:
    session.check_label(args.label)
    creds = _prompt_login(args.username, "accounts add")
    if creds is None:
        return EXIT_ERROR
    p, became_active = accounts.add(args.label, *creds)
    print(
        f"Saved account {args.label}: {p.get('name')} ({p.get('user_no')}). "
        "Login and session are in the Keychain."
    )
    if became_active:
        print(f"{args.label} is now the active account.")
    else:
        print(f"Switch to it with `tronclass switch {args.label}`.")
    return 0


def cmd_accounts_use(args: argparse.Namespace) -> int:
    p, signed_in = accounts.use(args.label)
    if args.json:
        _print_json({"ok": True, "account": args.label, "signed_in": signed_in, "user": _who(p)})
        return 0
    how = " (signed in again with the saved login)" if signed_in else ""
    print(f"Now using account {args.label}: {p.get('name')} ({p.get('user_no')}){how}.")
    return 0


def cmd_accounts_remove(args: argparse.Namespace) -> int:
    removed = accounts.remove(args.label)
    print(
        f"Account {args.label} removed: its saved login and session are gone from the Keychain."
        if removed
        else f"No saved account {args.label}."
    )
    return 0


def _semester_courses(
    courses: list[dict[str, Any]], semester: str | None
) -> tuple[str | None, list[dict[str, Any]]]:
    code = semester or api.current_semester(courses, fmt.now().date())
    return code, [c for c in courses if c["semester"] == code]


TODO_TYPES = {"urp_pending_survey": "survey"}


def _status(item: dict[str, Any]) -> str:
    if item["type"] != "homework":
        return TODO_TYPES.get(item["type"], item["type"] or "?")
    return {True: "submitted", False: "not submitted"}.get(item["submitted"], "status unknown")


def cmd_todos(args: argparse.Namespace) -> int:
    todos = api.fetch_todos(_http(args))
    if args.not_submitted:
        todos = [t for t in todos if t["submitted"] is not True]
    if args.json:
        _print_json({"ok": True, "count": len(todos), "todos": todos})
        return 0
    if not todos:
        print("Nothing to do.")
        return 0
    ref = fmt.now()
    due_w = max(fmt.width(fmt.when(t["end_time"], ref=ref)) for t in todos)
    print(f"To do ({len(todos)}), soonest deadline first. Times are Taiwan time.")
    for t in todos:
        due = fmt.pad(fmt.when(t["end_time"], ref=ref), due_w)
        rest = fmt.pad(fmt.left(t["end_time"], ref=ref), 9)
        course = fmt.pad(t["course_name"] or "", 18)
        title = fmt.pad(t["title"] or "", 30)
        tail = f"[{t['id']}]" if t["id"] else t.get("url", "")
        print(f"  {due}  {rest}  {course}  {title}  {fmt.pad(_status(t), 13)}  {tail}")
    return 0


def cmd_courses(args: argparse.Namespace) -> int:
    courses = api.fetch_courses(_http(args))
    if args.all:
        code, shown = None, courses
    else:
        code, shown = _semester_courses(courses, args.semester)
    if args.json:
        _print_json({"ok": True, "semester": code, "count": len(shown), "courses": shown})
        return 0
    if not shown:
        print(f"No courses for semester {code}." if code else "No courses.")
        return 0
    groups: dict[str, list[dict[str, Any]]] = {}
    for c in shown:
        groups.setdefault(c["semester"] or "other", []).append(c)
    order = sorted((s for s in groups if s != "other"), reverse=True)
    order += ["other"] if "other" in groups else []
    for sem in order:
        print(f"{sem} ({len(groups[sem])} courses)")
        for c in groups[sem]:
            teachers = "、".join(c["instructors"])
            print(f"  {c['id']:>7}  {fmt.pad(c['name'] or '', 34)}  {teachers}")
    return 0


def cmd_announcements(args: argparse.Namespace) -> int:
    http = _http(args)
    courses = api.fetch_courses(http)
    if args.course is not None:
        chosen = [c for c in courses if c["id"] == args.course]
        if not chosen:
            raise TronClassError(
                f"course {args.course} is not one of your courses; see `courses --all`"
            )
        code = chosen[0]["semester"]
    else:
        code, chosen = _semester_courses(courses, None)
    calls = [lambda c=c: api.fetch_course_bulletins(http, c) for c in chosen]
    if args.school:
        calls.append(lambda: api.fetch_school_bulletins(http, page_size=args.limit))
    items = api.newest_first([b for group in api.parallel(calls) for b in group])[: args.limit]
    if args.json:
        _print_json({"ok": True, "semester": code, "count": len(items), "announcements": items})
        return 0
    where = f"course {chosen[0]['name']}" if args.course is not None else f"{code} courses"
    if args.school:
        where += " and school-wide"
    if not items:
        print(f"No announcements in {where}.")
        return 0
    ref = fmt.now()
    print(f"Announcements in {where}, newest first ({len(items)}):")
    for b in items:
        source = "全校 (school)" if b["scope"] == "school" else (b["course_name"] or "")
        print(
            f"\n  {fmt.when(b['created_at'], ref=ref, date_only=True):<10}  "
            f"{fmt.pad(source, 18)}  {b['title']}  [{b['id']}]"
        )
        if args.full:
            for line in b["text"].splitlines():
                print(f"      {line}" if line else "")
        elif b["text"]:
            print(f"      {fmt.one_line(b['text'], 100)}")
        for f in b["attachments"]:
            print(f"      📎 {f['name']} ({fmt.size(f['size'])})  [{f['id']}]")
    return 0


def _group_text(hw: dict[str, Any]) -> str:
    if hw["group"] is None:
        return "group homework, but you are not in a group yet"
    name = hw["group"]["name"]
    return f"{name + '; ' if name else ''}one submission counts for the whole group"


def cmd_homework(args: argparse.Namespace) -> int:
    hw = api.fetch_homework(_http(args), args.id)
    if args.json:
        _print_json({"ok": True, "homework": hw})
        return 0
    ref = fmt.now()
    state = "closed" if hw["is_closed"] else "open"
    rules = [
        (hw["homework_type"] or "?").replace("_", " "),
        "resubmission open" if hw["resubmit_open"] else "no resubmission",
        "unlimited submissions"
        if hw["submit_limit"] is None
        else f"up to {hw['submit_limit']} submissions",
    ]
    if hw["allow_retract"]:
        rules.append("can be withdrawn")
    latest = next((s for s in hw["submissions"] if not s["is_draft"]), None)
    status = (
        f"submitted {fmt.when(latest['submitted_at'], ref=ref)} "
        f"({len(hw['submissions'])} submission{'' if len(hw['submissions']) == 1 else 's'})"
        if latest
        else "not submitted"
    )
    print(f"{hw['title']}  [{hw['id']}]")
    print(f"Course:   {hw['course_name'] or '?'} ({hw['course_id']})")
    print(
        f"Window:   {fmt.when(hw['start_time'], ref=ref)} → {fmt.when(hw['end_time'], ref=ref)}"
        f"  {fmt.left(hw['end_time'], ref=ref)}  ({state})"
    )
    print(f"Rules:    {'; '.join(rules)}")
    if hw["submit_by_group"]:
        print(f"Group:    {_group_text(hw)}")
    print(f"Status:   {status}")
    if hw["description"]:
        print("\nDescription:")
        for line in hw["description"].splitlines():
            print(f"  {line}" if line else "")
    if hw["attachments"]:
        print("\nAttachments from the teacher:")
        for f in hw["attachments"]:
            print(f"  - {f['name']} ({fmt.size(f['size'])})  [{f['id']}]")
    if hw["submissions"]:
        whose = "Your group's" if hw["group"] else "Your"
        print(f"\n{whose} submissions, newest first:")
        for s in hw["submissions"]:
            files = (
                ", ".join(f"{f['name']} ({fmt.size(f['size'])}) [{f['id']}]" for f in s["files"])
                or "no files"
            )
            score = s["final_score"] if s["final_score"] is not None else s["score"]
            draft = " (draft)" if s["is_draft"] else ""
            shown = score if score is not None else "—"
            print(f"  {fmt.when(s['submitted_at'], ref=ref)}{draft}  {files}  score: {shown}")
            if s["instructor_comment"]:
                print(f"    Teacher: {fmt.one_line(s['instructor_comment'], 100)}")
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    saved = download(_http(args), args.upload_id, Path(args.to), name=args.name, force=args.force)
    if args.json:
        _print_json(
            {"ok": True, "upload_id": args.upload_id, "path": str(saved.path), "bytes": saved.bytes}
        )
    else:
        print(f"Saved {saved.path} ({fmt.size(saved.bytes)}).")
    return 0


def cmd_resources(args: argparse.Namespace) -> int:
    data = list_resources(_http(args), page=args.page, page_size=args.limit)
    if args.json:
        _print_json({"ok": True, **data})
        return 0
    ref = fmt.now()
    print(
        f"Resources (個人資源), newest first: page {data['page']} of {data['pages']}, "
        f"{data['total']} in all."
    )
    for f in data["files"]:
        kind = "folder" if f["is_folder"] else fmt.size(f["size"])
        print(
            f"  {f['id']:>9}  {fmt.when(f['created_at'], ref=ref, date_only=True):<10}  "
            f"{kind:>9}  {f['name']}"
        )
    return 0


def cmd_upload(args: argparse.Namespace) -> int:
    http = _http(args)
    plan = plan_upload(http, Path(args.file))
    preview = {
        "action": "upload to Resources",
        "file": str(plan.path),
        "name": plan.name,
        "size": plan.size,
        "content_type": plan.content_type,
        "same_name_in_resources": [{"id": f["id"], "size": f["size"]} for f in plan.same_name],
    }
    if not args.apply:
        if args.json:
            _print_json({"ok": True, "applied": False, "preview": preview})
            return 0
        print("Would upload to your TronClass Resources (個人資源, top folder):")
        print(f"  File:  {plan.name} ({fmt.size(plan.size)}, {plan.content_type})")
        print(f"  From:  {plan.path}")
        if plan.same_name:
            ids = ", ".join(f"{f['id']} ({fmt.size(f['size'])})" for f in plan.same_name)
            print(f"  Note:  Resources already has a file with this name: {ids}")
        print("This only adds the file to Resources; it does not submit any homework.")
        print("Nothing was sent. Run again with --apply to upload.")
        return 0
    result = apply_upload(http, plan)
    if args.json:
        _print_json({"ok": True, "applied": True, "upload": result})
        return 0
    print(
        f"Uploaded {result['name']} ({fmt.size(result['size'])}) to Resources as upload "
        f"{result['id']}."
    )
    if result["in_resources"]:
        print(
            f"Checked: listed in Resources, size {result['listed_size']} bytes, "
            f"status {result['status']}."
        )
    else:
        print("Not listed in Resources yet; check with `tronclass resources`.")
    return 0


def cmd_submit(args: argparse.Namespace) -> int:
    http = _http(args)
    plan = plan_submit(http, args.id, args.upload, [Path(f) for f in args.file or []])
    hw = plan.homework
    placeholders = [f"<new upload: {up.name}>" for up in plan.new_files]
    preview = {
        "action": "submit homework",
        "activity_id": hw["id"],
        "title": hw["title"],
        "course_id": hw["course_id"],
        "course_name": hw["course_name"],
        "end_time": hw["end_time"],
        "files": [{"id": f["id"], "name": f["name"], "size": f["size"]} for f in plan.files],
        "new_uploads": [
            {
                "file": str(up.path),
                "name": up.name,
                "size": up.size,
                "same_name_in_resources": [f["id"] for f in up.same_name],
            }
            for up in plan.new_files
        ],
        "submitted_before": plan.submitted_before,
        "submit_limit": hw["submit_limit"],
        "over_draft": plan.draft_id,
        "group": hw["group"],
        "allow_retract": hw["allow_retract"],
        "request": {
            "method": plan.method,
            "path": f"/api/course/activities/{hw['id']}/submissions",
            "body": submit_body(plan, placeholders),
        },
    }
    if not args.apply:
        if args.json:
            _print_json({"ok": True, "applied": False, "preview": preview})
            return 0
        ref = fmt.now()
        limit = "no limit" if hw["submit_limit"] is None else f"limit {hw['submit_limit']}"
        print("Would submit this homework:")
        print(f"  Homework: {hw['title']}  [{hw['id']}]")
        print(f"  Course:   {hw['course_name'] or '?'} ({hw['course_id']})")
        print(
            f"  Due:      {fmt.when(hw['end_time'], ref=ref)}  {fmt.left(hw['end_time'], ref=ref)}"
        )
        if hw["group"]:
            print(f"  Group:    {_group_text(hw)}")
        for f in plan.files:
            print(f"  File:     {f['name']} ({fmt.size(f['size'])})  [{f['id']}]")
        for up in plan.new_files:
            print(f"  File:     {up.name} ({fmt.size(up.size)})  [uploaded first, from {up.path}]")
            if up.same_name:
                ids = ", ".join(str(f["id"]) for f in up.same_name)
                print(f"            (Resources already has a file with this name: {ids})")
        print(f"  This is:  submission {plan.submitted_before + 1} ({limit})")
        if plan.draft_id is not None:
            whose = "your group's" if hw["group"] else "your"
            print(f"  Draft:    turns {whose} saved draft {plan.draft_id} into this submission")
        print(
            "  Retract:  "
            + (
                "allowed before grading (撤回 turns it back into a draft)"
                if hw["allow_retract"]
                else "not allowed by the teacher"
            )
        )
        if plan.new_files:
            print("With --apply the local files go to Resources first, then it is submitted once.")
        print("The teacher will see this submission.")
        print("Nothing was sent. Run again with --apply to submit.")
        return 0
    result = apply_submit(http, plan)
    if args.json:
        _print_json({"ok": True, "applied": True, "submission": result})
        return 0 if result["confirmed"] else EXIT_ERROR
    if result["confirmed"]:
        print(
            f"Submitted {hw['title']}: submission {result['submission_id']} at "
            f"{fmt.when(result['submitted_at'])}."
        )
        for f in result["files"]:
            print(f"  File: {f['name']} ({fmt.size(f['size'])})  [{f['id']}]")
        if result["uploaded"]:
            ids = ", ".join(str(u["id"]) for u in result["uploaded"])
            print(f"Uploaded to Resources first: {ids}.")
        print("Checked: it is in your submission list.")
        return 0
    print(
        f"TronClass accepted the request, but the submission list does not show it yet. "
        f"Check with `tronclass homework {hw['id']}` before submitting again.",
        file=sys.stderr,
    )
    return EXIT_ERROR


def cmd_retract(args: argparse.Namespace) -> int:
    if args.apply and args.submission is None:
        raise TronClassError(
            "--apply needs --submission ID; run the preview first, it shows the exact command"
        )
    http = _http(args)
    plan = plan_retract(http, args.id, args.submission)
    hw, sub = plan.homework, plan.submission
    if not args.apply:
        if args.json:
            preview = {
                "action": "withdraw submission",
                "activity_id": hw["id"],
                "title": hw["title"],
                "course_id": hw["course_id"],
                "course_name": hw["course_name"],
                "end_time": hw["end_time"],
                "group": hw["group"],
                "submission_id": sub["id"],
                "submitted_at": sub["submitted_at"],
                "files": sub["files"],
                "replaces_drafts": hw["draft_ids"],
                "still_submitted_after": plan.others,
            }
            _print_json({"ok": True, "applied": False, "preview": preview})
            return 0
        ref = fmt.now()
        print("Would withdraw (撤回) this submission:")
        print(f"  Homework:   {hw['title']}  [{hw['id']}]")
        print(f"  Course:     {hw['course_name'] or '?'} ({hw['course_id']})")
        due, left = fmt.when(hw["end_time"], ref=ref), fmt.left(hw["end_time"], ref=ref)
        print(f"  Due:        {due}  {left}")
        if hw["group"]:
            print("  Group:      this withdraws it for your whole group")
        print(f"  Submission: {sub['id']}, handed in {fmt.when(sub['submitted_at'], ref=ref)}")
        for f in sub["files"]:
            print(f"  File:       {f['name']} ({fmt.size(f['size'])})  [{f['id']}]")
        if hw["draft_ids"]:
            print("  Draft:      the saved draft will be replaced and lost")
        print("It becomes a draft that the teacher cannot see.")
        if plan.others:
            print(f"Other submissions that stay handed in: {plan.others}.")
        else:
            print("Nothing will be handed in for this homework until you submit again.")
        print("Nothing was sent. To withdraw it, run:")
        account = f"--account {args.account} " if args.account else ""
        print(f"  tronclass {account}retract {hw['id']} --submission {sub['id']} --apply")
        return 0
    result = apply_retract(http, plan)
    if args.json:
        _print_json({"ok": True, "applied": True, "retraction": result})
        return 0 if result["confirmed"] else EXIT_ERROR
    if not result["confirmed"]:
        print(
            f"TronClass accepted the request, but submission {sub['id']} is still listed as "
            f"handed in. Check with `tronclass homework {hw['id']}`.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    print(f"Withdrew submission {sub['id']} of {hw['title']}. Checked: it is no longer handed in.")
    if not result["still_submitted"]:
        print(f"Nothing is handed in now. Due {fmt.when(hw['end_time'])}.")
    return 0


def cmd_logout(args: argparse.Namespace) -> int:
    label = accounts.resolve(args.account)
    removed = session.delete(label)
    where = f" of account {label}" if label else ""
    print(
        f"Stored session{where} removed from the Keychain."
        if removed
        else f"No stored session{where}."
    )
    if label and session.has_login(label):
        print(f"The saved login stays; `tronclass accounts remove {label}` forgets it too.")
    return 0


def _positive(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError("must be between 1 and 100")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tronclass",
        description="scu-tronclass-cli: unofficial CLI for TronClass at Soochow University.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--account",
        metavar="LABEL",
        help="run this one command as a saved account (default: the active account)",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser(
        "login", help="sign in (password typed at a hidden prompt); keeps only the session"
    )
    p.add_argument("--username", help="student number (prompted if omitted)")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("doctor", help="check the stored session and show who is signed in")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("todos", help="your agenda: open homework and surveys, soonest first")
    p.add_argument("--not-submitted", action="store_true", help="hide homework already submitted")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_todos)

    p = sub.add_parser("courses", help="this semester's courses")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--semester", metavar="CODE", help="a semester code such as 115-1")
    g.add_argument("--all", action="store_true", help="every semester")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_courses)

    p = sub.add_parser("announcements", help="course announcements, newest first")
    p.add_argument("--course", type=int, metavar="ID", help="one course (any semester)")
    p.add_argument("--school", action="store_true", help="include school-wide announcements")
    p.add_argument(
        "--limit", type=_positive, default=10, metavar="N", help="at most N (default 10)"
    )
    p.add_argument("--full", action="store_true", help="print the whole text")
    p.add_argument("--json", action="store_true", help="machine-readable output (always full text)")
    p.set_defaults(func=cmd_announcements)

    p = sub.add_parser("homework", help="one homework: rules, description, your submissions")
    p.add_argument("id", type=int, help="the homework id (shown by `todos`)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_homework)

    p = sub.add_parser(
        "download", help="save an attachment (ids in [brackets] in homework / announcements)"
    )
    p.add_argument("upload_id", type=int, help="the attachment id")
    p.add_argument("--to", default=".", metavar="DIR", help="folder to save into (default: here)")
    p.add_argument("--name", help="file name to use (default: the name on TronClass)")
    p.add_argument("--force", action="store_true", help="replace an existing file of that name")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("resources", help="your Resources (個人資源) files, newest first")
    p.add_argument("--page", type=_positive, default=1, metavar="N", help="page number")
    p.add_argument("--limit", type=_positive, default=20, metavar="N", help="files per page")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_resources)

    p = sub.add_parser("upload", help="add a file to Resources (preview; --apply to send)")
    p.add_argument("file", help="the local file")
    p.add_argument("--apply", action="store_true", help="really upload (default: preview only)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_upload)

    p = sub.add_parser("submit", help="submit a homework (preview; --apply to send)")
    p.add_argument("id", type=int, help="the homework's activity id")
    p.add_argument(
        "--file",
        action="append",
        metavar="PATH",
        help="a local file, uploaded to Resources first (repeat for several)",
    )
    p.add_argument(
        "--upload",
        type=int,
        action="append",
        metavar="ID",
        help="a file already in Resources, by upload id (repeat for several)",
    )
    p.add_argument("--apply", action="store_true", help="really submit (default: preview only)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("retract", help="withdraw a submission (preview; --apply to send)")
    p.add_argument("id", type=int, help="the homework's activity id")
    p.add_argument(
        "--submission",
        type=int,
        metavar="ID",
        help="which submission (default for the preview: the latest); required with --apply",
    )
    p.add_argument("--apply", action="store_true", help="really withdraw (default: preview only)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_retract)

    p = sub.add_parser("logout", help="forget the stored session (local only)")
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser("accounts", help="saved accounts: list, add, use, remove")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_accounts_list)
    acc = p.add_subparsers(dest="accounts_command", metavar="ACTION")
    a = acc.add_parser("list", help="saved accounts and which one is active")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    a.set_defaults(func=cmd_accounts_list)
    a = acc.add_parser(
        "add", help="save an account's login (hidden prompt) and session in the Keychain"
    )
    a.add_argument("label", help="a short name: letters, digits, '_' or '-'")
    a.add_argument("--username", help="student number (prompted if omitted)")
    a.set_defaults(func=cmd_accounts_add)
    a = acc.add_parser("use", help="make an account active (signs in again if needed)")
    a.add_argument("label", help="the account label")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    a.set_defaults(func=cmd_accounts_use)
    a = acc.add_parser("remove", help="forget an account's saved login and session")
    a.add_argument("label", help="the account label")
    a.set_defaults(func=cmd_accounts_remove)

    p = sub.add_parser("switch", help="make a saved account active (same as `accounts use`)")
    p.add_argument("label", help="the account label")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_accounts_use)
    return parser


def _relogin_hint(args: argparse.Namespace) -> str:
    """When the account has a saved login, `switch` can sign in again without a password prompt."""
    if getattr(args, "func", None) is cmd_accounts_use:
        return ""
    try:
        label = accounts.resolve(args.account)
        if label is not None and session.has_login(label):
            return f" (saved login: `tronclass switch {label}` signs in again)"
    except TronClassError:
        pass
    return ""


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except NotSignedIn as exc:
        message = str(exc) + _relogin_hint(args)
        if getattr(args, "json", False):
            _print_json({"ok": False, "error": "not_signed_in", "message": message})
        else:
            print(f"Not signed in: {message}", file=sys.stderr)
        return EXIT_NOT_SIGNED_IN
    except TronClassError as exc:
        if getattr(args, "json", False):
            _print_json({"ok": False, "error": "error", "message": str(exc)})
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
