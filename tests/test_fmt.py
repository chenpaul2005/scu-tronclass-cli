import datetime as dt
import unittest

from scu_tronclass_cli import fmt

REF = dt.datetime(2026, 11, 26, 12, 0, tzinfo=fmt.TAIPEI)


class FmtTest(unittest.TestCase):
    def test_when_is_taiwan_time(self) -> None:
        self.assertEqual(fmt.when("2026-12-31T15:59:00Z", ref=REF), "12-31 23:59")
        self.assertEqual(fmt.when("2027-01-04T15:59:00Z", ref=REF), "2027-01-04 23:59")
        self.assertEqual(fmt.when("2026-12-31T15:59:00Z", ref=REF, date_only=True), "12-31")
        self.assertEqual(fmt.when(None), "—")
        self.assertEqual(fmt.when("not a time"), "—")

    def test_left(self) -> None:
        self.assertEqual(fmt.left("2026-12-09T15:59:00Z", ref=REF), "in 13 d")
        self.assertEqual(fmt.left("2026-11-26T09:00:00Z", ref=REF), "in 5 h")
        self.assertEqual(fmt.left("2026-11-24T04:00:00Z", ref=REF), "2 d late")
        self.assertEqual(fmt.left(None, ref=REF), "")

    def test_cjk_width(self) -> None:
        self.assertEqual(fmt.width("資料ab"), 6)
        self.assertEqual(fmt.pad("資料", 6), "資料  ")
        self.assertEqual(fmt.cut("示範課程導論", 7), "示範課…")
        self.assertEqual(fmt.width(fmt.pad("示範課程導論", 7)), 7)

    def test_size(self) -> None:
        self.assertEqual(fmt.size(512), "512 B")
        self.assertEqual(fmt.size(5872025), "5.6 MB")
        self.assertEqual(fmt.size(None), "?")


if __name__ == "__main__":
    unittest.main()
