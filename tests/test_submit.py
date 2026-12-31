import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from fakes import FIXTURES, FakeHttp, fixture_json, ok_json, resp

from scu_tronclass_cli.cli import main
from scu_tronclass_cli.client import BASE_URL, NotSignedIn, TronClassError
from scu_tronclass_cli.submit import apply_submit, plan_submit

NOW = dt.datetime(2026, 12, 1, 4, 0, tzinfo=dt.UTC)
SUBMIT = f"{BASE_URL}/api/course/activities/2001/submissions"
RESOURCES = f"{BASE_URL}/api/user/resources"


def raw(name: str) -> Any:
    return json.loads((FIXTURES / "api" / name).read_text(encoding="utf-8"))


def activity(**changes: Any) -> dict[str, Any]:
    a = raw("activity_homework.json")
    data = changes.pop("data", {})
    a.update(changes)
    a["data"].update(data)
    return a


def submission(i: int, upload_ids: list[int], *, draft: bool = False) -> dict[str, Any]:
    return {
        "id": i,
        "submitted_at": None if draft else "2026-12-01T04:00:00Z",
        "is_draft": draft,
        "is_latest_version": not draft,
        "can_retract": True,
        "uploads": [{"id": u, "name": f"file{u}.ipynb", "size": 10} for u in upload_ids],
        "comment": "",
    }


def homework_routes(a: dict[str, Any] | None = None, subs: list | None = None) -> list:
    return [
        ("GET", f"{BASE_URL}/api/activities/2001/students/42/", ok_json({"list": subs or []})),
        ("GET", f"{BASE_URL}/api/activities/2001", ok_json(a or activity())),
        ("GET", f"{BASE_URL}/api/profile", fixture_json("profile.json")),
        ("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json")),
    ]


def resources_route(*ids: int, status: str = "ready", pages: int = 1) -> tuple:
    files = [
        {"id": i, "name": f"file{i}.ipynb", "size": 10, "is_folder": False, "status": status}
        for i in ids
    ]
    return ("GET", RESOURCES, ok_json({"uploads": files, "page": 1, "pages": pages, "total": 1}))


class SubmitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("scu_tronclass_cli.submit.fmt.now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)


class PlanTest(SubmitTestCase):
    def test_plan_first_submission(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route(900)])
        plan = plan_submit(http, 2001, [900])
        self.assertEqual((plan.method, plan.draft_id, plan.submitted_before), ("POST", None, 0))
        self.assertEqual([f["name"] for f in plan.files], ["file900.ipynb"])
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_draft_is_submitted_over(self) -> None:
        subs = [submission(8001, [1], draft=True), submission(8002, [2], draft=True)]
        plan = plan_submit(
            FakeHttp([*homework_routes(subs=subs), resources_route(900)]), 2001, [900]
        )
        self.assertEqual((plan.method, plan.draft_id), ("PUT", 8001))

    def test_group_homework_uses_the_group_list(self) -> None:
        a = activity(submit_by_group=True, group_id=77, group_set_name="分組")
        sub = {**submission(8100, [1]), "group": {"id": 77, "name": "第一組"}}
        routes = [
            ("GET", f"{BASE_URL}/api/activities/2001/groups/77/", ok_json({"list": [sub]})),
            *homework_routes(a)[1:],
        ]
        plan = plan_submit(FakeHttp([*routes, resources_route(900)]), 2001, [900])
        self.assertEqual(plan.homework["group"], {"id": 77, "name": "第一組", "group_set": "分組"})
        self.assertEqual((plan.method, plan.submitted_before), ("POST", 1))
        self.assertTrue(plan.homework["submitted"])

    def test_searches_further_pages(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route(1, pages=2), resources_route(900)])
        plan = plan_submit(http, 2001, [900])
        self.assertEqual(plan.files[0]["id"], 900)

    def test_refusals(self) -> None:
        cases = {
            "closed": (activity(is_closed=True), [], [900]),
            "due": (activity(end_time="2026-11-30T15:59:00Z"), [], [900]),
            "not started": (activity(is_in_progress=False), [], [900]),
            "no group": (activity(submit_by_group=True, group_id=None), [], [900]),
            "mode": (activity(data={"mode": "multiple"}), [], [900]),
            "type": (activity(data={"homework_type": "online_text"}), [], [900]),
            "limit": (activity(data={"submit_times": 1}), [submission(1, [5])], [900]),
            "resubmit": (activity(is_resubmit_open=False), [submission(1, [5])], [900]),
        }
        for label, (a, subs, ids) in cases.items():
            with self.subTest(label), self.assertRaises(TronClassError):
                plan_submit(FakeHttp(homework_routes(a, subs)), 2001, ids)

    def test_bad_upload_ids(self) -> None:
        with self.assertRaises(TronClassError):
            plan_submit(FakeHttp([]), 2001, [])
        with self.assertRaises(TronClassError):
            plan_submit(FakeHttp([]), 2001, [900, 900])
        with self.assertRaises(TronClassError) as ctx:
            plan_submit(FakeHttp([*homework_routes(), resources_route(1)]), 2001, [900])
        self.assertIn("900", str(ctx.exception))
        with self.assertRaises(TronClassError):
            plan_submit(
                FakeHttp([*homework_routes(), resources_route(900, status="processing")]),
                2001,
                [900],
            )


class ApplyTest(SubmitTestCase):
    def plan(self, subs: list | None = None):  # noqa: ANN201
        return plan_submit(
            FakeHttp([*homework_routes(subs=subs), resources_route(900)]), 2001, [900]
        )

    def test_posts_the_page_body_and_confirms(self) -> None:
        http = FakeHttp(
            [
                ("POST", SUBMIT, ok_json({"submission": {"id": 7100}, "message": "ok"})),
                *homework_routes(subs=[submission(7100, [900])]),
            ]
        )
        result = apply_submit(http, self.plan())
        method, url, body, ctype = http.bodies[0]
        self.assertEqual((method, url), ("POST", SUBMIT))
        self.assertEqual(ctype, "application/json;charset=UTF-8")
        self.assertEqual(
            json.loads(body),
            {
                "comment": "",
                "uploads": [900],
                "slides": [],
                "is_draft": False,
                "mode": "normal",
                "other_resources": [],
                "uploads_in_rich_text": [],
            },
        )
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["submission_id"], 7100)
        self.assertEqual([m for m, _, _ in http.sent].count("POST"), 1)

    def test_put_over_draft(self) -> None:
        plan = self.plan(subs=[submission(8001, [1], draft=True)])
        http = FakeHttp(
            [
                ("PUT", SUBMIT, ok_json({"submission": {"id": 8001}})),
                *homework_routes(subs=[submission(8001, [900])]),
            ]
        )
        result = apply_submit(http, plan)
        self.assertEqual(json.loads(http.bodies[0][2])["submission_id"], 8001)
        self.assertTrue(result["confirmed"])

    def test_not_listed_is_not_confirmed(self) -> None:
        http = FakeHttp(
            [("POST", SUBMIT, ok_json({"submission": {"id": 7100}})), *homework_routes()]
        )
        self.assertFalse(apply_submit(http, self.plan())["confirmed"])

    def test_failed_check_says_it_was_accepted(self) -> None:
        http, ready = (
            FakeHttp([("POST", SUBMIT, ok_json({"submission": {"id": 7100}}))]),
            self.plan(),
        )
        with (
            mock.patch(
                "scu_tronclass_cli.submit.api.fetch_homework", side_effect=TronClassError("down")
            ),
            self.assertRaises(TronClassError) as ctx,
        ):
            apply_submit(http, ready)
        self.assertIn("accepted the submission", str(ctx.exception))

    def test_refused_is_not_retried(self) -> None:
        body = json.dumps({"message": "已截止"}, ensure_ascii=False)
        http = FakeHttp([("POST", SUBMIT, resp(400, SUBMIT, body))])
        with self.assertRaises(TronClassError) as ctx:
            apply_submit(http, self.plan())
        self.assertIn("已截止", str(ctx.exception))
        self.assertEqual(len(http.sent), 1)

    def test_server_error_says_check_first(self) -> None:
        http = FakeHttp([("POST", SUBMIT, resp(502, SUBMIT))])
        with self.assertRaises(TronClassError) as ctx:
            apply_submit(http, self.plan())
        self.assertIn("may or may not", str(ctx.exception))
        self.assertEqual(len(http.sent), 1)

    def test_expired_session(self) -> None:
        with self.assertRaises(NotSignedIn):
            apply_submit(FakeHttp([("POST", SUBMIT, resp(401, SUBMIT))]), self.plan())


class SubmitCommandTest(SubmitTestCase):
    def test_preview_sends_nothing(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route(900)])
        out = io.StringIO()
        with (
            mock.patch("scu_tronclass_cli.cli._http", return_value=http),
            contextlib.redirect_stdout(out),
        ):
            code = main(["submit", "2001", "--upload", "900"])
        self.assertEqual(code, 0)
        self.assertIn("Nothing was sent", out.getvalue())
        self.assertIn("file900.ipynb", out.getvalue())
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_a_file_is_required(self) -> None:
        http = FakeHttp([])
        err = io.StringIO()
        with (
            mock.patch("scu_tronclass_cli.cli._http", return_value=http),
            contextlib.redirect_stderr(err),
        ):
            code = main(["submit", "2001"])
        self.assertEqual(code, 1)
        self.assertIn("--file", err.getvalue())
        self.assertEqual(http.sent, [])


def uploaded(i: int, name: str, *, ready: bool = True) -> dict[str, Any]:
    return {
        "id": i,
        "name": name,
        "size": 13,
        "storage_type": "MEDIA",
        "upload_host": "tcmedia.scu.edu.tw",
        "in_resources": ready,
        "listed_size": 13 if ready else None,
        "status": "ready" if ready else None,
    }


class FileTestCase(SubmitTestCase):
    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.file = self.folder / "HW_00000000_測試.ipynb"
        self.file.write_bytes(b'{"cells": []}')

    def plan(self):  # noqa: ANN201
        return plan_submit(FakeHttp([*homework_routes(), resources_route()]), 2001, [], [self.file])


class FilePlanTest(FileTestCase):
    def test_file_only(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route()])
        plan = plan_submit(http, 2001, None, [self.file])
        self.assertEqual(plan.files, [])
        self.assertEqual([(u.name, u.size) for u in plan.new_files], [(self.file.name, 13)])
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_file_and_upload(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route(), resources_route(900)])
        plan = plan_submit(http, 2001, [900], [self.file])
        self.assertEqual([f["id"] for f in plan.files], [900])
        self.assertEqual(len(plan.new_files), 1)

    def test_same_file_twice(self) -> None:
        again = self.folder / "." / self.file.name
        with self.assertRaises(TronClassError):
            plan_submit(FakeHttp([]), 2001, [], [self.file, again])

    def test_homework_checked_before_files(self) -> None:
        # A closed homework fails before the local file is even looked at.
        missing = self.folder / "missing.ipynb"
        with self.assertRaises(TronClassError) as ctx:
            plan_submit(FakeHttp(homework_routes(activity(is_closed=True))), 2001, [], [missing])
        self.assertIn("closed", str(ctx.exception))


class FileApplyTest(FileTestCase):
    def test_uploads_then_submits_once(self) -> None:
        seen: list[str] = []

        def fake_upload(http, up):  # noqa: ANN001, ANN202
            seen.append(up.name)
            return uploaded(950, up.name)

        http = FakeHttp(
            [
                ("POST", SUBMIT, ok_json({"submission": {"id": 7100}})),
                *homework_routes(subs=[submission(7100, [950])]),
            ]
        )
        result = apply_submit(http, self.plan(), upload=fake_upload)
        self.assertEqual(seen, [self.file.name])
        self.assertEqual(json.loads(http.bodies[0][2])["uploads"], [950])
        self.assertTrue(result["confirmed"])
        self.assertEqual([u["id"] for u in result["uploaded"]], [950])

    def test_refused_submit_names_the_upload(self) -> None:
        http = FakeHttp([("POST", SUBMIT, resp(400, SUBMIT, '{"message": "no"}'))])
        with self.assertRaises(TronClassError) as ctx:
            apply_submit(http, self.plan(), upload=lambda h, up: uploaded(950, up.name))
        self.assertIn("--upload 950", str(ctx.exception))

    def test_upload_not_ready_stops_before_submit(self) -> None:
        http = FakeHttp([])
        with self.assertRaises(TronClassError) as ctx:
            apply_submit(
                http, self.plan(), upload=lambda h, up: uploaded(950, up.name, ready=False)
            )
        self.assertIn("nothing was submitted", str(ctx.exception))
        self.assertEqual(http.sent, [])

    def test_second_upload_fails(self) -> None:
        other = self.folder / "data.csv"
        other.write_bytes(b"a,b\n")
        plan = plan_submit(
            FakeHttp([*homework_routes(), resources_route(), resources_route()]),
            2001,
            [],
            [self.file, other],
        )

        def flaky(http, up):  # noqa: ANN001, ANN202
            if up.name == "data.csv":
                raise TronClassError("sending the file failed (HTTP 500)")
            return uploaded(950, up.name)

        http = FakeHttp([])
        with self.assertRaises(TronClassError) as ctx:
            apply_submit(http, plan, upload=flaky)
        self.assertIn("--upload 950", str(ctx.exception))
        self.assertEqual(http.sent, [])

    def test_preview_command(self) -> None:
        http = FakeHttp([*homework_routes(), resources_route()])
        out = io.StringIO()
        with (
            mock.patch("scu_tronclass_cli.cli._http", return_value=http),
            contextlib.redirect_stdout(out),
        ):
            code = main(["submit", "2001", "--file", str(self.file)])
        self.assertEqual(code, 0)
        self.assertIn("uploaded first", out.getvalue())
        self.assertIn("Nothing was sent", out.getvalue())
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})


if __name__ == "__main__":
    unittest.main()
