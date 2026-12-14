"""The mock CSMS HTTP upload must stay inside its uploads folder [B5-002].

Each test starts the real handler on 127.0.0.1 with a free port and sends raw requests, the way a
charger (or another host on the bench LAN) would."""
from __future__ import annotations

import http.client
import socket
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app folder on sys.path)
from evac.clock import Clock
from evac.ocpp.csms import MAX_UPLOAD_BYTES, MockCsms, upload_name


class UploadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="evac upload é & "))
        self.work = self.tmp / "run"
        self.csms = MockCsms(Clock(1.0), workdir=self.work, host="127.0.0.1", http_port=0)
        self.csms._start_http()
        self.port = self.csms._http.server_address[1]
        self.token = self.csms.upload_token
        self.uploads = self.work / "uploads"

    def tearDown(self) -> None:
        self.csms.close()

    def _send(self, method: str, path: str, body: bytes = b"data", length: int | None = None) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path, skip_accept_encoding=True)
        conn.putheader("Content-Length", str(len(body) if length is None else length))
        conn.endheaders()
        if length is None:
            conn.send(body)
        status = conn.getresponse().status
        conn.close()
        return status

    def _all_files(self) -> set[Path]:
        return {p for p in self.tmp.rglob("*") if p.is_file()}

    def test_backslash_traversal_stays_in_uploads(self) -> None:
        self.assertEqual(self._send("PUT", f"/u/{self.token}/..%5C..%5Cx.bat"), 200)
        self.assertEqual(self._all_files(), {self.uploads / "x.bat"})

    def test_absolute_windows_path_stays_in_uploads(self) -> None:
        self.assertEqual(self._send("PUT", f"/u/{self.token}/C:%5CUsers%5CPublic%5Cpwn.txt"), 200)
        self.assertEqual(self._all_files(), {self.uploads / "pwn.txt"})
        self.assertFalse(Path("C:/Users/Public/pwn.txt").exists())

    def test_raw_backslash_path_stays_in_uploads(self) -> None:
        self.assertEqual(self._send("PUT", f"/u/{self.token}/..\\..\\..\\evil.bat"), 200)
        self.assertEqual(self._all_files(), {self.uploads / "evil.bat"})

    def test_no_token_is_404(self) -> None:
        self.assertEqual(self._send("PUT", "/x.bin"), 404)
        self.assertEqual(self._send("POST", "/upload/x.bin"), 404)
        self.assertEqual(self._send("PUT", "/u/wrong-token/x.bin"), 404)
        self.assertEqual(self._all_files(), set())

    def test_oversized_body_is_refused_without_reading_it(self) -> None:
        start = time.monotonic()
        self.assertEqual(self._send("PUT", f"/u/{self.token}/big.bin", length=1024 ** 3), 413)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(self._all_files(), set())

    def test_missing_or_zero_length_is_refused(self) -> None:
        self.assertEqual(self._send("PUT", f"/u/{self.token}/a.bin", length=0), 413)
        self.assertEqual(self._all_files(), set())

    def test_same_name_twice_never_overwrites(self) -> None:
        self.assertEqual(self._send("PUT", f"/u/{self.token}/diag.log", b"first"), 200)
        self.assertEqual(self._send("PUT", f"/u/{self.token}/diag.log", b"second"), 200)
        self.assertEqual((self.uploads / "diag.log").read_bytes(), b"first")
        self.assertEqual((self.uploads / "diag_2.log").read_bytes(), b"second")

    def test_upload_url_carries_the_token(self) -> None:
        self.assertIn(f"/u/{self.token}/", self.csms.upload_url)
        self.assertGreaterEqual(len(self.token), 20)

    def test_body_is_cut_at_content_length(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        sock.sendall(f"PUT /u/{self.token}/cut.bin HTTP/1.1\r\nHost: x\r\nContent-Length: 3\r\n\r\nabcdef".encode())
        self.assertIn(b"200", sock.recv(100))
        sock.close()
        self.assertEqual((self.uploads / "cut.bin").read_bytes(), b"abc")


class UploadNameTest(unittest.TestCase):
    def test_names(self) -> None:
        t = "tok"
        self.assertEqual(upload_name("/u/tok/report.zip", t), "report.zip")
        self.assertEqual(upload_name("/u/tok/", t), "diagnostics.bin")
        self.assertEqual(upload_name("/u/tok/..", t), "diagnostics.bin")
        self.assertEqual(upload_name("/u/tok/a/b/c.txt?x=1", t), "c.txt")
        self.assertIsNone(upload_name("/u/other/x", t))
        self.assertIsNone(upload_name("/u/tokx/x", t))
        self.assertIsNone(upload_name("/x", ""))
        self.assertEqual(MAX_UPLOAD_BYTES, 64 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
