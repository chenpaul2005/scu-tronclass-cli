import contextlib
import io
import json
import unittest
from typing import Any
from unittest import mock

from fakes import FakeHttp, ok_json, resp
from test_submit import SubmitTestCase, activity, homework_routes, submission

from scu_tronclass_cli.cli import main
from scu_tronclass_cli.client import BASE_URL, NotSignedIn, TronClassError
from scu_tronclass_cli.retract import apply_retract, plan_retract

RETRACT = f"{BASE_URL}/api/submissions/7100/retract"
SUBS = [submission(7100, [900]), {**submission(7099, [899]), "is_latest_version": False}]


def plan(subs: list | None = None, **changes: Any):  # noqa: ANN201
    http = FakeHttp(homework_routes(activity(**changes), SUBS if subs is None else subs))
    return plan_retract(http, 2001)


class PlanRetractTest(SubmitTestCase):
    def test_latest_by_default(self) -> None:
        http = FakeHttp(homework_routes(subs=SUBS))
        p = plan_retract(http, 2001)
        self.assertEqual((p.submission["id"], p.others), (7100, 1))
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_chosen_submission(self) -> None:
        p = plan_retract(FakeHttp(homework_routes(subs=SUBS)), 2001, 7099)
        self.assertEqual(p.submission["id"], 7099)
        with self.assertRaises(TronClassError):
            plan_retract(FakeHttp(homework_routes(subs=SUBS)), 2001, 1)

    def test_refusals(self) -> None:
        one = submission(7100, [900])
        cases: dict[str, tuple[list, dict[str, Any]]] = {
            "nothing": ([], {}),
            "only a draft": ([submission(7100, [900], draft=True)], {}),
            "closed": ([one], {"is_closed": True}),
            "due": ([one], {"end_time": "2026-11-30T15:59:00Z"}),
            "teacher": ([one], {"data": {"allow_retract": False}}),
            "graded": ([{**one, "can_retract": False}], {}),
            "sent back": ([{**one, "is_redo": True}], {}),
            "by teacher": ([{**one, "submit_by_instructor": True}], {}),
        }
        for label, (subs, changes) in cases.items():
            with self.subTest(label), self.assertRaises(TronClassError):
                plan(subs, **changes)


class ApplyRetractTest(SubmitTestCase):
    def test_puts_once_and_confirms(self) -> None:
        after = [submission(7100, [900], draft=True), SUBS[1]]
        http = FakeHttp([("PUT", RETRACT, ok_json({})), *homework_routes(subs=after)])
        result = apply_retract(http, plan())
        self.assertEqual(http.bodies[0], ("PUT", RETRACT, b"", None))
        self.assertEqual([m for m, _, _ in http.sent].count("PUT"), 1)
        self.assertTrue(result["confirmed"])
        self.assertEqual((result["still_submitted"], result["draft_ids"]), (1, [7100]))

    def test_still_listed_is_not_confirmed(self) -> None:
        http = FakeHttp([("PUT", RETRACT, ok_json({})), *homework_routes(subs=SUBS)])
        self.assertFalse(apply_retract(http, plan())["confirmed"])

    def test_failures_are_not_retried(self) -> None:
        cases = {
            "no longer be withdrawn": resp(400, RETRACT, json.dumps({"code": 40001})),
            "refused": resp(403, RETRACT, "{}"),
            "may or may not": resp(502, RETRACT),
        }
        for text, answer in cases.items():
            http = FakeHttp([("PUT", RETRACT, answer)])
            with self.subTest(text), self.assertRaises(TronClassError) as ctx:
                apply_retract(http, plan())
            self.assertIn(text, str(ctx.exception))
            self.assertEqual(len(http.sent), 1)

    def test_expired_session(self) -> None:
        with self.assertRaises(NotSignedIn):
            apply_retract(FakeHttp([("PUT", RETRACT, resp(401, RETRACT))]), plan())

    def test_failed_check_says_it_was_accepted(self) -> None:
        http, ready = FakeHttp([("PUT", RETRACT, ok_json({}))]), plan()
        with (
            mock.patch(
                "scu_tronclass_cli.retract.api.fetch_homework", side_effect=TronClassError("down")
            ),
            self.assertRaises(TronClassError) as ctx,
        ):
            apply_retract(http, ready)
        self.assertIn("accepted the withdrawal", str(ctx.exception))


class RetractCommandTest(SubmitTestCase):
    def run_cli(self, http: FakeHttp, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("scu_tronclass_cli.cli._http", return_value=http),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            return main(["retract", *argv]), out.getvalue(), err.getvalue()

    def test_preview_sends_nothing(self) -> None:
        http = FakeHttp(homework_routes(subs=SUBS[:1]))
        code, out, _ = self.run_cli(http, "2001")
        self.assertEqual(code, 0)
        self.assertIn("retract 2001 --submission 7100 --apply", out)
        self.assertIn("Nothing will be handed in", out)
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_apply_needs_the_submission_id(self) -> None:
        http = FakeHttp([])
        code, _, err = self.run_cli(http, "2001", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("--submission", err)
        self.assertEqual(http.sent, [])


if __name__ == "__main__":
    unittest.main()
