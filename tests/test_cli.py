import contextlib
import datetime as dt
import io
import json
import unittest
from unittest import mock

from fakes import FakeHttp, FakeKeychain, fixture_json, resp
from test_api import todo_routes

from scu_tronclass_cli import __version__, fmt
from scu_tronclass_cli.cli import main
from scu_tronclass_cli.client import BASE_URL

NOW = dt.datetime(2026, 11, 26, 12, 0, tzinfo=fmt.TAIPEI)


def run(argv: list[str], routes: list | None = None) -> tuple[int, str, str, FakeHttp | None]:
    """Run the CLI against canned responses; returns exit code, stdout, stderr, the fake."""
    http = FakeHttp(routes) if routes is not None else None
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch("scu_tronclass_cli.cli._http", return_value=http),
        mock.patch("scu_tronclass_cli.session._security", FakeKeychain()),
        mock.patch("scu_tronclass_cli.fmt.now", return_value=NOW),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        code = main(argv)
    return code, out.getvalue(), err.getvalue(), http


class CliTest(unittest.TestCase):
    def test_no_arguments_prints_help(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main([])
        self.assertEqual(code, 0)
        self.assertIn("usage: tronclass", out.getvalue())

    def test_version(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            main(["--version"])
        self.assertEqual(exit_info.exception.code, 0)
        self.assertIn(__version__, out.getvalue())


class TodosCommandTest(unittest.TestCase):
    def test_human(self) -> None:
        code, out, _, _ = run(["todos"], todo_routes())
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("To do (4)", lines[0])
        self.assertIn("Homework 99", lines[1])
        self.assertIn("in 13 d", lines[1])
        self.assertIn("not submitted", lines[1])
        self.assertIn("submitted", lines[3])
        self.assertIn("survey", lines[4])

    def test_json_not_submitted(self) -> None:
        code, out, _, _ = run(["todos", "--json", "--not-submitted"], todo_routes())
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([t["id"] for t in data["todos"]], [3001, 2002, 0])

    def test_not_signed_in(self) -> None:
        with (
            mock.patch("scu_tronclass_cli.session.load", return_value=None),
            mock.patch("scu_tronclass_cli.session._security", FakeKeychain()),
        ):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["todos", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["error"], "not_signed_in")

    def test_expired_session_human(self) -> None:
        code, _, err, _ = run(["todos"], [("GET", f"{BASE_URL}/api/todos", resp(401, ""))])
        self.assertEqual(code, 2)
        self.assertIn("tronclass login", err)


class CoursesCommandTest(unittest.TestCase):
    def test_current_semester_only(self) -> None:
        routes = [("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json"))]
        code, out, _, _ = run(["courses", "--json"], routes)
        data = json.loads(out)
        self.assertEqual((code, data["semester"], data["count"]), (0, "115-1", 2))

    def test_all_groups_newest_first(self) -> None:
        routes = [("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json"))]
        _, out, _, _ = run(["courses", "--all"], routes)
        heads = [line for line in out.splitlines() if not line.startswith(" ")]
        self.assertEqual(heads, ["115-1 (2 courses)", "114-2 (1 courses)", "other (1 courses)"])


class AnnouncementsCommandTest(unittest.TestCase):
    def routes(self) -> list:
        return [
            ("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json")),
            (
                "GET",
                f"{BASE_URL}/api/courses/1001/bulletins",
                fixture_json("course_bulletins_1001.json"),
            ),
            (
                "GET",
                f"{BASE_URL}/api/courses/1002/bulletins",
                fixture_json("course_bulletins_1002.json"),
            ),
            ("GET", f"{BASE_URL}/api/org-bulletin/bulletins", fixture_json("org_bulletins.json")),
        ]

    def test_current_courses_newest_first(self) -> None:
        code, out, _, http = run(["announcements", "--json"], self.routes())
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([b["id"] for b in data["announcements"]], [401, 402])
        assert http is not None
        self.assertFalse(any("org-bulletin" in u for _, u, _ in http.sent))

    def test_school_and_limit(self) -> None:
        _, out, _, _ = run(["announcements", "--school", "--limit", "2", "--json"], self.routes())
        self.assertEqual([b["id"] for b in json.loads(out)["announcements"]], [146, 401])

    def test_unknown_course(self) -> None:
        code, _, err, _ = run(["announcements", "--course", "5"], self.routes())
        self.assertEqual(code, 1)
        self.assertIn("not one of your courses", err)

    def test_human_shows_attachment(self) -> None:
        _, out, _, _ = run(["announcements", "--course", "1002"], self.routes())
        self.assertIn("專案說明", out)
        self.assertIn("名單.pdf (144.0 KB)", out)


class HomeworkCommandTest(unittest.TestCase):
    def test_human(self) -> None:
        routes = [
            (
                "GET",
                f"{BASE_URL}/api/activities/2001/students/42/",
                fixture_json("submission_list.json"),
            ),
            ("GET", f"{BASE_URL}/api/activities/2001", fixture_json("activity_homework.json")),
            ("GET", f"{BASE_URL}/api/profile", fixture_json("profile.json")),
            ("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json")),
        ]
        code, out, _, http = run(["homework", "2001"], routes)
        self.assertEqual(code, 0)
        self.assertIn("Status:   submitted 10-08 14:00 (1 submission)", out)
        self.assertIn("unlimited submissions; can be withdrawn", out)
        self.assertIn("my_report.pdf (5.6 MB)", out)
        assert http is not None
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_id_must_be_a_number(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            main(["homework", "../profile"])


if __name__ == "__main__":
    unittest.main()
