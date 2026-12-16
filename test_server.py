"""Unit and integration tests for server.py."""

import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

import server


def make_docx_bytes(paragraphs: list[str]) -> bytes:
    """Create a minimal valid .docx archive in memory."""
    body_xml = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


class SummariserUnitTests(unittest.TestCase):
    def test_load_env_files_reads_env_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "GEMINI_API_KEY.env").write_text(
                'GEMINI_API_KEY="test-key-123"\n', encoding="utf-8"
            )
            with patch.dict("os.environ", {}, clear=True):
                server.load_env_files(tmp_path)
                self.assertEqual(server.os.environ.get("GEMINI_API_KEY"), "test-key-123")

    def test_extract_docx_text(self) -> None:
        docx = make_docx_bytes(["First paragraph.", "Second paragraph."])
        text = server.extract_docx_text(docx)
        self.assertIn("First paragraph.", text)
        self.assertIn("Second paragraph.", text)

    def test_build_gemini_parts_pdf(self) -> None:
        upload = server.UploadedFile(
            filename="sample.pdf",
            content_type="application/pdf",
            data=b"%PDF-1.4 sample",
        )
        parts = server.build_gemini_parts(pasted_text="", uploaded_file=upload)
        inline_parts = [p for p in parts if "inlineData" in p]
        self.assertEqual(len(inline_parts), 1)
        self.assertEqual(inline_parts[0]["inlineData"]["mimeType"], "application/pdf")

    def test_build_gemini_parts_rejects_unsupported_extension(self) -> None:
        upload = server.UploadedFile(
            filename="archive.exe",
            content_type="application/octet-stream",
            data=b"MZ",
        )
        with self.assertRaises(server.SummariserError) as ctx:
            server.build_gemini_parts(pasted_text="", uploaded_file=upload)
        self.assertIn("Unsupported file type", ctx.exception.message)

    def test_parse_multipart_form(self) -> None:
        boundary = "----TestBoundary123"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="model"\r\n\r\n'
            "gemini-4-hydrogen\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="text"\r\n\r\n'
            "Hello world\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="note.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
            "File body\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        fields, uploaded = server.parse_multipart_form(
            f"multipart/form-data; boundary={boundary}", body
        )
        self.assertEqual(fields["model"], "gemini-4-hydrogen")
        self.assertEqual(fields["text"], "Hello world")
        self.assertIsNotNone(uploaded)
        assert uploaded is not None
        self.assertEqual(uploaded.filename, "note.txt")
        self.assertEqual(uploaded.data, b"File body")


class SummariserHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.SummariserHandler)
        self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def test_health_and_index(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("AI Document Summariser", html)

        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health") as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["defaultModel"], "gemini-3.5-flash-lite")

    def test_summarize_endpoint_mocked_gemini(self) -> None:
        fake_response = {
            "summary": "- Bullet one\n- Bullet two",
            "model": "gemini-3.5-flash-lite",
            "latencyMs": 120,
            "usage": {"promptTokens": 10, "outputTokens": 12, "totalTokens": 22},
        }
        boundary = "----HttpTestBoundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="model"\r\n\r\n'
            "gemini-3.5-flash-lite\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="text"\r\n\r\n'
            "This is a sample document about quarterly planning.\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")

        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/summarize",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with patch("server.call_gemini_generate_content", return_value=fake_response):
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["summary"], "- Bullet one\n- Bullet two")

    def test_summarize_endpoint_empty_input_returns_400(self) -> None:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/summarize",
            data=json.dumps({"text": "   "}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 400)

    def test_run_server_uses_0000_and_port_env(self) -> None:
        with patch.dict("os.environ", {"PORT": "10000"}, clear=True):
            with patch("server.load_env_files"):
                with patch("server.ThreadingHTTPServer") as mock_httpd:
                    server.run_server()
                    mock_httpd.assert_called_once_with(
                        ("0.0.0.0", 10000), server.SummariserHandler
                    )
                    mock_httpd.return_value.serve_forever.assert_called_once()
                    mock_httpd.return_value.server_close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
