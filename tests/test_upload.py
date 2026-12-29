import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeHttp, ok_json, resp

from scu_tronclass_cli.cli import main
from scu_tronclass_cli.client import BASE_URL, NotSignedIn, TronClassError
from scu_tronclass_cli.upload import apply_upload, multipart, plan_upload

LIST = f"{BASE_URL}/api/user/resources"
CREATE = f"{BASE_URL}/api/uploads"
MEDIA_URL = "https://tcmedia.scu.edu.tw/upload/abc?token=t"


def resources(*files: dict) -> object:
    return ok_json({"uploads": list(files), "page": 1, "pages": 1, "total": len(files)})


def record(i: int, name: str, size: int) -> dict:
    return {
        "id": i,
        "name": name,
        "size": size,
        "type": "file",
        "is_folder": False,
        "status": "ready",
        "created_at": "2026-11-26T08:00:00Z",
        "reference_count": 0,
    }


def created(storage: str = "S3", transcoder: str | None = "WRPC", url: str = MEDIA_URL) -> object:
    return ok_json(
        {"id": 900, "upload_url": url, "storage_type": storage, "transcoder": transcoder}
    )


class UploadTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.file = Path(self._dir.name).resolve() / "HW11_00000000_測試.ipynb"
        self.file.write_bytes(b'{"cells": []}')

    def tearDown(self) -> None:
        self._dir.cleanup()


class PlanTest(UploadTestCase):
    def test_plan_and_same_name(self) -> None:
        http = FakeHttp([("GET", LIST, resources(record(5, self.file.name, 3)))])
        plan = plan_upload(http, self.file)
        self.assertEqual((plan.name, plan.size), (self.file.name, 13))
        self.assertEqual(plan.content_type, "application/octet-stream")
        self.assertEqual([f["id"] for f in plan.same_name], [5])
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})

    def test_rejects_missing_and_empty(self) -> None:
        with self.assertRaises(TronClassError):
            plan_upload(FakeHttp([]), self.file.with_name("nope.ipynb"))
        empty = self.file.with_name("empty.txt")
        empty.write_bytes(b"")
        with self.assertRaises(TronClassError):
            plan_upload(FakeHttp([]), empty)


class MultipartTest(unittest.TestCase):
    def test_shape(self) -> None:
        body, ctype = multipart('a"b\n.ipynb', "application/octet-stream", b"DATA")
        boundary = ctype.split("boundary=")[1]
        self.assertTrue(body.startswith(f"--{boundary}\r\n".encode()))
        self.assertIn(b'name="file"; filename="a\\"b.ipynb"', body)
        self.assertIn(b"\r\n\r\nDATA\r\n", body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))

    def test_utf8_name(self) -> None:
        body, _ = multipart("測試.ipynb", "application/octet-stream", b"x")
        self.assertIn("測試.ipynb".encode(), body)


class ApplyTest(UploadTestCase):
    def plan(self):  # noqa: ANN201
        return plan_upload(FakeHttp([("GET", LIST, resources())]), self.file)

    def test_s3_wrpc_raw_put_to_media_without_cookies(self) -> None:
        puts: list = []
        http = FakeHttp(
            [
                ("POST", f"{CREATE}/900/callback", ok_json({})),
                ("POST", CREATE, created()),
                ("GET", LIST, resources(record(900, self.file.name, 13))),
            ]
        )
        result = apply_upload(
            http, self.plan(), media_put=lambda u, b, c: puts.append((u, b, c)) or 200
        )
        method, url, body, ctype = http.bodies[0]
        self.assertEqual((method, url, ctype), ("POST", CREATE, "application/json;charset=UTF-8"))
        sent = json.loads(body)
        self.assertEqual((sent["name"], sent["size"]), (self.file.name, 13))
        self.assertIsNone(sent["parent_type"])
        self.assertEqual(puts, [(MEDIA_URL, b'{"cells": []}', "application/octet-stream")])
        self.assertEqual(
            [u for m, u, _ in http.sent if m == "POST"], [CREATE, f"{CREATE}/900/callback"]
        )
        self.assertTrue(result["in_resources"])
        self.assertEqual(result["listed_size"], 13)
        self.assertEqual(result["upload_host"], "tcmedia.scu.edu.tw")

    def test_default_storage_multipart_on_tronclass_host(self) -> None:
        put_url = f"{BASE_URL}/api/uploads/900/blob"
        http = FakeHttp(
            [
                ("POST", CREATE, created(storage="LOCAL", transcoder=None, url=put_url)),
                ("PUT", put_url, ok_json({})),
                ("GET", LIST, resources(record(900, self.file.name, 13))),
            ]
        )
        apply_upload(http, self.plan(), media_put=lambda *a: self.fail("no media PUT expected"))
        _, _, body, ctype = next(b for b in http.bodies if b[0] == "PUT")
        self.assertTrue(ctype.startswith("multipart/form-data; boundary="))
        self.assertIn(b'{"cells": []}', body)
        self.assertNotIn("/callback", " ".join(u for _, u, _ in http.sent))

    def test_unsupported_storage_is_cleaned_up(self) -> None:
        http = FakeHttp(
            [
                ("POST", CREATE, created(storage="QINIU", transcoder=None)),
                ("DELETE", f"{CREATE}/900", ok_json({})),
            ]
        )
        with self.assertRaises(TronClassError) as ctx:
            apply_upload(http, self.plan(), media_put=lambda *a: self.fail("must not send"))
        self.assertIn("QINIU", str(ctx.exception))
        self.assertIn("deleted", str(ctx.exception))

    def test_unexpected_host_is_refused_and_cleaned_up(self) -> None:
        http = FakeHttp(
            [
                ("POST", CREATE, created(url="https://evil.example/put?token=t")),
                ("DELETE", f"{CREATE}/900", ok_json({})),
            ]
        )
        with self.assertRaises(TronClassError) as ctx:
            apply_upload(http, self.plan(), media_put=lambda *a: self.fail("must not send"))
        self.assertNotIn("token", str(ctx.exception))

    def test_failed_put_is_cleaned_up(self) -> None:
        http = FakeHttp([("POST", CREATE, created()), ("DELETE", f"{CREATE}/900", ok_json({}))])
        with self.assertRaises(TronClassError) as ctx:
            apply_upload(http, self.plan(), media_put=lambda *a: 403)
        self.assertIn("HTTP 403", str(ctx.exception))
        self.assertEqual(http.sent[-1][0], "DELETE")

    def test_expired_session(self) -> None:
        http = FakeHttp([("POST", CREATE, resp(401, CREATE))])
        with self.assertRaises(NotSignedIn):
            apply_upload(http, self.plan())

    def test_changed_file(self) -> None:
        plan = self.plan()
        self.file.write_bytes(b"longer than before")
        with self.assertRaises(TronClassError):
            apply_upload(FakeHttp([]), plan)


class UploadCommandTest(UploadTestCase):
    def test_preview_sends_nothing(self) -> None:
        http = FakeHttp([("GET", LIST, resources())])
        out = io.StringIO()
        with (
            mock.patch("scu_tronclass_cli.cli._http", return_value=http),
            contextlib.redirect_stdout(out),
        ):
            code = main(["upload", str(self.file)])
        self.assertEqual(code, 0)
        self.assertIn("Nothing was sent", out.getvalue())
        self.assertEqual({m for m, _, _ in http.sent}, {"GET"})


if __name__ == "__main__":
    unittest.main()
