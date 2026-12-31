import io
import tempfile
import unittest
from email.message import Message
from pathlib import Path

from fakes import FakeHttp, resp

from scu_tronclass_cli.client import BASE_URL, NotSignedIn, TronClassError
from scu_tronclass_cli.download import blob_location, download, safe_name

MEDIA = (
    "https://tcmedia.scu.edu.tw/download/file/abc?name=Starter.ipynb&nonce=n&timestamp=1&token=t"
)
BLOB = f"{BASE_URL}/api/uploads/7/blob"


def redirect(location: str = MEDIA):  # noqa: ANN201
    return resp(302, BLOB, "", Location=location)


class FakeMedia(io.BytesIO):
    def __init__(self, body: bytes, length: int | None = None) -> None:
        super().__init__(body)
        self.headers = Message()
        if length is not None:
            self.headers["Content-Length"] = str(length)


class SafeNameTest(unittest.TestCase):
    def test_cases(self) -> None:
        self.assertEqual(safe_name("名單.pdf", 1), "名單.pdf")
        self.assertEqual(safe_name("../../etc/passwd", 1), "passwd")
        self.assertEqual(safe_name("a\\b.txt", 1), "b.txt")
        self.assertEqual(safe_name(".bashrc", 1), "upload-1")
        self.assertEqual(safe_name("", 1), "upload-1")
        self.assertEqual(safe_name(None, 1), "upload-1")
        self.assertEqual(safe_name("x\ny.txt", 1), "xy.txt")
        self.assertEqual(safe_name('作業 1: "a"?.pdf', 1), "作業 1_ _a__.pdf")
        self.assertEqual(safe_name("report.", 1), "report")
        self.assertEqual(safe_name("CON.txt", 1), "upload-1")
        self.assertEqual(safe_name("console.txt", 1), "console.txt")


class BlobLocationTest(unittest.TestCase):
    def test_media_redirect(self) -> None:
        url, name = blob_location(FakeHttp([("GET", BLOB, redirect())]), 7)
        self.assertEqual((url, name), (MEDIA, "Starter.ipynb"))

    def test_rejects_other_hosts(self) -> None:
        for loc in ("https://evil.example/f?token=t", "http://tcmedia.scu.edu.tw/f"):
            with self.subTest(loc=loc), self.assertRaises(TronClassError) as ctx:
                blob_location(FakeHttp([("GET", BLOB, redirect(loc))]), 7)
            self.assertNotIn("token", str(ctx.exception))

    def test_signed_out(self) -> None:
        for r in (resp(401, BLOB), redirect(f"{BASE_URL}/cas/login?service=x")):
            with self.subTest(status=r.status), self.assertRaises(NotSignedIn):
                blob_location(FakeHttp([("GET", BLOB, r)]), 7)

    def test_not_found_and_unexpected(self) -> None:
        for status in (404, 200, 500):
            with self.subTest(status=status), self.assertRaises(TronClassError):
                blob_location(FakeHttp([("GET", BLOB, resp(status, BLOB))]), 7)


class DownloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.folder = Path(self._dir.name).resolve()

    def tearDown(self) -> None:
        self._dir.cleanup()

    def run_download(self, body: bytes = b"{}", length: int | None = 2, **kw):  # noqa: ANN003, ANN201
        seen: list[str] = []

        def opener(url: str) -> FakeMedia:
            seen.append(url)
            return FakeMedia(body, length)

        http = FakeHttp([("GET", BLOB, redirect())])
        saved = download(http, 7, self.folder, opener=opener, **kw)
        return saved, http, seen

    def leftovers(self) -> list[str]:
        return [p.name for p in self.folder.iterdir() if p.name.endswith(".part")]

    def test_saves_with_site_name(self) -> None:
        saved, http, seen = self.run_download()
        self.assertEqual(saved.path, self.folder / "Starter.ipynb")
        self.assertEqual(saved.path.read_bytes(), b"{}")
        self.assertEqual(saved.bytes, 2)
        # Only the blob request goes through the session client; the media link is separate.
        self.assertEqual([u for _, u, _ in http.sent], [BLOB])
        self.assertEqual(seen, [MEDIA])
        self.assertEqual(self.leftovers(), [])

    def test_never_overwrites_without_force(self) -> None:
        (self.folder / "Starter.ipynb").write_text("mine")
        with self.assertRaises(TronClassError) as ctx:
            self.run_download()
        self.assertIn("--force", str(ctx.exception))
        self.assertEqual((self.folder / "Starter.ipynb").read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.leftovers(), [])

    def test_force_replaces(self) -> None:
        (self.folder / "Starter.ipynb").write_text("mine")
        saved, _, _ = self.run_download(force=True)
        self.assertEqual(saved.path.read_bytes(), b"{}")

    def test_name_option_cannot_escape_folder(self) -> None:
        saved, _, _ = self.run_download(name="../escape.ipynb")
        self.assertEqual(saved.path, self.folder / "escape.ipynb")

    def test_incomplete_download_leaves_nothing(self) -> None:
        with self.assertRaises(TronClassError) as ctx:
            self.run_download(body=b"{", length=2)
        self.assertIn("incomplete", str(ctx.exception))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_missing_folder(self) -> None:
        with self.assertRaises(TronClassError):
            download(FakeHttp([]), 7, self.folder / "nope")


if __name__ == "__main__":
    unittest.main()
