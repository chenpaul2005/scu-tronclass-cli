import datetime as dt
import json
import unittest

from fakes import FIXTURES, FakeHttp, fixture_json, ok_json, resp

from scu_tronclass_cli import api
from scu_tronclass_cli.client import BASE_URL, NotSignedIn, TronClassError


def raw(name: str):  # noqa: ANN201
    return json.loads((FIXTURES / "api" / name).read_text(encoding="utf-8"))


def courses() -> list[dict]:
    return [api.norm_course(c) for c in raw("my_courses.json")["courses"]]


class HtmlToTextTest(unittest.TestCase):
    def test_blocks_lists_and_entities(self) -> None:
        html = raw("activity_homework.json")["data"]["description"]
        self.assertEqual(
            api.html_to_text(html), "請完成以下事項：\n\n- 整理資料\n- 比較分群結果\n\n繳交 PDF。"
        )

    def test_empty_and_script(self) -> None:
        self.assertEqual(api.html_to_text(None), "")
        self.assertEqual(api.html_to_text("<p>a<script>alert(1)</script>b</p>"), "ab")


class CoursesTest(unittest.TestCase):
    def test_norm_course(self) -> None:
        c = courses()[1]
        self.assertEqual(c["semester"], "115-1")
        self.assertEqual(c["instructors"], ["李老師", "陳助教"])

    def test_group_without_semester_code(self) -> None:
        self.assertIsNone(courses()[3]["semester"])

    def test_current_semester(self) -> None:
        cs = courses()
        self.assertEqual(api.current_semester(cs, dt.date(2026, 11, 26)), "115-1")
        self.assertEqual(api.current_semester(cs, dt.date(2026, 5, 1)), "114-2")
        # Summer break: the most recent semester that has started.
        self.assertEqual(api.current_semester(cs, dt.date(2026, 8, 1)), "114-2")
        self.assertIsNone(api.current_semester([], dt.date(2026, 8, 1)))


def todo_routes() -> list:
    return [
        ("GET", f"{BASE_URL}/api/todos?no-intercept=true", fixture_json("todos.json")),
        (
            "GET",
            f"{BASE_URL}/api/courses/1001/homework-activities",
            fixture_json("homework_activities_1001.json"),
        ),
        (
            "GET",
            f"{BASE_URL}/api/courses/1002/homework-activities",
            fixture_json("homework_activities_1002.json"),
        ),
    ]


class TodosTest(unittest.TestCase):
    def test_submitted_flag_and_order(self) -> None:
        http = FakeHttp(todo_routes())
        todos = api.fetch_todos(http)
        self.assertEqual(
            [(t["id"], t["submitted"]) for t in todos],
            [(3001, False), (2002, False), (2001, True), (0, None)],
        )
        survey = todos[-1]
        self.assertEqual(survey["type"], "urp_pending_survey")
        self.assertIsNone(survey["course_id"])
        self.assertTrue(survey["url"].startswith("https://api.sys.scu.edu.tw/"))

    def test_only_gets(self) -> None:
        http = FakeHttp(todo_routes())
        api.fetch_todos(http)
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})
        self.assertTrue(all("page_size=100" in u for _, u, _ in http.sent[1:]))

    def test_expired_session(self) -> None:
        http = FakeHttp([("GET", f"{BASE_URL}/api/todos", resp(401, ""))])
        with self.assertRaises(NotSignedIn):
            api.fetch_todos(http)


class HomeworkListTest(unittest.TestCase):
    def test_follows_pages(self) -> None:
        row = raw("homework_activities_1002.json")["homework_activities"][0]
        first = {"homework_activities": [row], "page": 1, "pages": 2}
        second = {"homework_activities": [{**row, "id": 3002}], "page": 2, "pages": 2}
        http = FakeHttp(
            [
                ("GET", f"{BASE_URL}/api/courses/1002/homework-activities?page=1", ok_json(first)),
                ("GET", f"{BASE_URL}/api/courses/1002/homework-activities?page=2", ok_json(second)),
            ]
        )
        self.assertEqual([h["id"] for h in api.fetch_course_homework(http, 1002)], [3001, 3002])


class HomeworkDetailTest(unittest.TestCase):
    def routes(self, activity: str = "activity_homework.json") -> list:
        return [
            (
                "GET",
                f"{BASE_URL}/api/activities/2001/students/42/",
                fixture_json("submission_list.json"),
            ),
            ("GET", f"{BASE_URL}/api/activities/2001", fixture_json(activity)),
            ("GET", f"{BASE_URL}/api/profile", fixture_json("profile.json")),
            ("GET", f"{BASE_URL}/api/my-courses", fixture_json("my_courses.json")),
        ]

    def test_detail(self) -> None:
        hw = api.fetch_homework(FakeHttp(self.routes()), 2001)
        self.assertEqual(hw["course_name"], "示範課程導論")
        self.assertTrue(hw["submitted"])
        self.assertIsNone(hw["submit_limit"])
        self.assertTrue(hw["allow_retract"])
        self.assertEqual(hw["attachments"], [{"id": 50, "name": "說明.pdf", "size": 2048}])
        self.assertEqual(hw["submissions"][0]["files"][0]["name"], "my_report.pdf")
        self.assertIn("- 比較分群結果", hw["description"])

    def test_not_homework(self) -> None:
        with self.assertRaises(TronClassError) as ctx:
            api.fetch_homework(FakeHttp(self.routes("activity_material.json")), 2001)
        self.assertIn("'material', not homework", str(ctx.exception))

    def test_draft_only_is_not_submitted(self) -> None:
        a = raw("activity_homework.json")
        sub = {**raw("submission_list.json")["list"][0], "is_draft": True}
        self.assertFalse(api.norm_homework(a, course_name=None, submissions=[sub])["submitted"])


class AnnouncementsTest(unittest.TestCase):
    def test_course_bulletin(self) -> None:
        c = courses()[0]
        http = FakeHttp(
            [
                (
                    "GET",
                    f"{BASE_URL}/api/courses/1001/bulletins",
                    fixture_json("course_bulletins_1001.json"),
                )
            ]
        )
        (b,) = api.fetch_course_bulletins(http, c)
        self.assertEqual(
            (b["scope"], b["course_name"], b["author"]), ("course", "示範課程導論", "王老師")
        )
        self.assertEqual(b["text"], "期中考訂於11/16(一)。\n\n11/19 停課一次")

    def test_school_bulletins_send_conditions(self) -> None:
        http = FakeHttp(
            [("GET", f"{BASE_URL}/api/org-bulletin/bulletins", fixture_json("org_bulletins.json"))]
        )
        (b,) = api.fetch_school_bulletins(http, page_size=5)
        self.assertEqual(b["scope"], "school")
        self.assertIn("conditions=%7B%7D", http.sent[0][1])
        self.assertIn("page_size=5", http.sent[0][1])

    def test_newest_first(self) -> None:
        items = [
            {"created_at": "2026-09-29T02:00:00Z"},
            {"created_at": None},
            {"created_at": "2026-10-19T02:00:00Z"},
        ]
        self.assertEqual(
            [i["created_at"] for i in api.newest_first(items)],
            ["2026-10-19T02:00:00Z", "2026-09-29T02:00:00Z", None],
        )


class GetJsonErrorsTest(unittest.TestCase):
    def test_messages_hide_query(self) -> None:
        for status, text in ((403, "refused"), (404, "not found"), (500, "HTTP 500")):
            http = FakeHttp([("GET", f"{BASE_URL}/api/x", resp(status, ""))])
            with self.subTest(status=status), self.assertRaises(TronClassError) as ctx:
                api.get_json(http, "/api/x?secret=1")
            self.assertIn(text, str(ctx.exception))
            self.assertNotIn("secret", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
