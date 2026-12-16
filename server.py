"""Simple local web server for AI Document Summariser using the Gemini REST API."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default as email_policy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

ALLOWED_MODELS = {
    "gemini-3.5-flash-lite": {
        "label": "Gemini 3.5 Flash-Lite (Fastest)",
        "thinking_level": "minimal",
    },
    "gemini-4-hydrogen": {
        "label": "Gemini 4 Hydrogen (Fast)",
        "thinking_level": "low",
    },
}
DEFAULT_MODEL = "gemini-3.5-flash-lite"

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".log",
    ".yaml",
    ".yml",
    ".xml",
    ".html",
    ".htm",
}
IMAGE_EXTENSIONS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_TEXT_CHARS = 400_000
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class SummariserError(Exception):
    """Domain error with an HTTP status code."""

    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.message = message
        self.status = int(status)


@dataclass
class UploadedFile:
    """In-memory representation of a multipart uploaded file."""

    filename: str
    content_type: str
    data: bytes


def load_env_files(base_dir: Path = BASE_DIR) -> None:
    """Load environment variables from .env and GEMINI_API_KEY.env if present."""
    for filename in (".env", "GEMINI_API_KEY.env"):
        env_path = base_dir / filename
        if not env_path.is_file():
            continue
        for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


def get_api_key() -> str:
    """Return GEMINI_API_KEY from environment or env files."""
    load_env_files()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SummariserError(
            "GEMINI_API_KEY is not configured. Add GEMINI_API_KEY=... to .env or GEMINI_API_KEY.env.",
            HTTPStatus.INTERNAL_SERVER_ERROR,
        )
    return api_key


def extract_docx_text(data: bytes) -> str:
    """Extract readable text from a .docx archive using only the standard library."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise SummariserError("Invalid .docx file: missing word/document.xml.")
            xml_bytes = archive.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise SummariserError("Could not read .docx file: invalid zip archive.") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise SummariserError("Could not parse .docx document contents.") from exc

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for para in root.findall(".//w:p", ns):
        runs = [node.text for node in para.findall(".//w:t", ns) if node.text]
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)

    text = "\n\n".join(paragraphs).strip()
    if not text:
        raise SummariserError("The uploaded .docx file does not contain any readable text.")
    return text


def build_gemini_parts(
    pasted_text: str,
    uploaded_file: UploadedFile | None,
) -> list[dict]:
    """Convert pasted text and/or an uploaded document into Gemini API content parts."""
    parts: list[dict] = []
    prompt_header = (
        "Summarize the provided content into a short, scannable bullet-point summary.\n"
        "Requirements:\n"
        "- Return 3 to 7 concise bullet points using '-' markdown bullets.\n"
        "- Capture the core purpose, key facts/findings, and any important decisions or action items.\n"
        "- Keep each bullet brief (1-2 sentences max) and avoid filler or introductory text.\n"
    )
    parts.append({"text": prompt_header})

    cleaned_text = pasted_text.strip()
    if cleaned_text:
        if len(cleaned_text) > MAX_TEXT_CHARS:
            raise SummariserError(
                f"Pasted text is too long ({len(cleaned_text):,} chars). Maximum is {MAX_TEXT_CHARS:,} characters."
            )
        parts.append({"text": f"\nPasted text:\n{cleaned_text}"})

    if uploaded_file is not None:
        if len(uploaded_file.data) == 0:
            raise SummariserError("The uploaded file is empty.")
        if len(uploaded_file.data) > MAX_UPLOAD_BYTES:
            raise SummariserError(
                f"Uploaded file exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."
            )

        ext = Path(uploaded_file.filename).suffix.lower()
        if ext in TEXT_EXTENSIONS:
            decoded = uploaded_file.data.decode("utf-8", errors="replace").strip()
            if not decoded:
                raise SummariserError("The uploaded text file is empty.")
            if len(decoded) > MAX_TEXT_CHARS:
                decoded = decoded[:MAX_TEXT_CHARS] + "\n\n[Truncated due to length limit]"
            parts.append({"text": f"\nUploaded document ({uploaded_file.filename}):\n{decoded}"})
        elif ext == ".docx":
            doc_text = extract_docx_text(uploaded_file.data)
            if len(doc_text) > MAX_TEXT_CHARS:
                doc_text = doc_text[:MAX_TEXT_CHARS] + "\n\n[Truncated due to length limit]"
            parts.append({"text": f"\nUploaded document ({uploaded_file.filename}):\n{doc_text}"})
        elif ext == ".pdf":
            parts.append({"text": f"\nUploaded PDF document ({uploaded_file.filename}):"})
            parts.append(
                {
                    "inlineData": {
                        "mimeType": "application/pdf",
                        "data": base64.b64encode(uploaded_file.data).decode("ascii"),
                    }
                }
            )
        elif ext in IMAGE_EXTENSIONS:
            parts.append({"text": f"\nUploaded document image ({uploaded_file.filename}):"})
            parts.append(
                {
                    "inlineData": {
                        "mimeType": IMAGE_EXTENSIONS[ext],
                        "data": base64.b64encode(uploaded_file.data).decode("ascii"),
                    }
                }
            )
        else:
            supported = ", ".join(sorted([*TEXT_EXTENSIONS, ".docx", ".pdf", *IMAGE_EXTENSIONS]))
            raise SummariserError(f"Unsupported file type '{ext or 'unknown'}'. Supported types: {supported}")

    if not cleaned_text and uploaded_file is None:
        raise SummariserError("Please paste text or upload a document to summarize.")

    return parts


def parse_multipart_form(content_type: str, body: bytes) -> tuple[dict[str, str], UploadedFile | None]:
    """Parse multipart/form-data without relying on deprecated stdlib cgi."""
    if not content_type or "multipart/form-data" not in content_type.lower():
        raise SummariserError("Expected multipart/form-data request.", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

    raw_message = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    msg = BytesParser(policy=email_policy).parsebytes(raw_message)
    if not msg.is_multipart():
        raise SummariserError("Malformed multipart request body.")

    fields: dict[str, str] = {}
    uploaded_file: UploadedFile | None = None

    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename is not None:
            if filename.strip():
                uploaded_file = UploadedFile(
                    filename=Path(filename).name,
                    content_type=part.get_content_type() or "application/octet-stream",
                    data=payload,
                )
        else:
            charset = part.get_content_charset() or "utf-8"
            fields[name] = payload.decode(charset, errors="replace")

    return fields, uploaded_file


def call_gemini_generate_content(
    parts: list[dict],
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
) -> dict:
    """Call Gemini generateContent REST API and return summary text and metadata."""
    if model not in ALLOWED_MODELS:
        raise SummariserError(f"Unsupported model '{model}'.")

    resolved_key = api_key or get_api_key()
    url = f"{GEMINI_API_BASE}/{model}:generateContent"

    model_cfg = ALLOWED_MODELS[model]
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 600,
            "thinkingConfig": {
                "thinkingLevel": model_cfg["thinking_level"],
            },
        },
    }

    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": resolved_key,
        },
        method="POST",
    )

    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw_response = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        message = f"Gemini API error ({exc.code})"
        try:
            err_json = json.loads(err_body)
            api_msg = err_json.get("error", {}).get("message")
            if api_msg:
                message = f"Gemini API error ({exc.code}): {api_msg}"
        except json.JSONDecodeError:
            pass
        status = HTTPStatus.BAD_GATEWAY if exc.code >= 500 else exc.code
        raise SummariserError(message, status=status) from exc
    except urllib.error.URLError as exc:
        raise SummariserError(
            f"Could not reach Gemini API: {exc.reason}",
            status=HTTPStatus.BAD_GATEWAY,
        ) from exc

    elapsed_ms = round((time.perf_counter() - started) * 1000)
    data = json.loads(raw_response)

    candidates = data.get("candidates") or []
    if not candidates:
        block_reason = data.get("promptFeedback", {}).get("blockReason")
        detail = f" ({block_reason})" if block_reason else ""
        raise SummariserError(
            f"Gemini did not return a summary{detail}.",
            status=HTTPStatus.BAD_GATEWAY,
        )

    candidate_parts = candidates[0].get("content", {}).get("parts") or []
    text_chunks = [
        p.get("text", "")
        for p in candidate_parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    summary = "\n".join(text_chunks).strip()
    if not summary:
        raise SummariserError(
            "Gemini returned an empty summary.",
            status=HTTPStatus.BAD_GATEWAY,
        )

    usage = data.get("usageMetadata") or {}
    return {
        "summary": summary,
        "model": model,
        "latencyMs": elapsed_ms,
        "usage": {
            "promptTokens": usage.get("promptTokenCount"),
            "outputTokens": usage.get("candidatesTokenCount"),
            "totalTokens": usage.get("totalTokenCount"),
        },
    }


class SummariserHandler(BaseHTTPRequestHandler):
    """HTTP request handler for static UI assets and /api/summarize."""

    server_version = "AIDocumentSummariser/1.0"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        """Keep console logging concise."""
        print(f"[{self.log_date_time_string()}] {format % args}")

    def send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def serve_static(self, rel_path: str) -> None:
        cleaned = rel_path.split("?", 1)[0].lstrip("/")
        if not cleaned:
            cleaned = "index.html"
        if ".." in Path(cleaned).parts:
            self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
            return

        target = (STATIC_DIR / cleaned).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        content_type, _ = mimetypes.guess_type(str(target))
        if not content_type:
            content_type = "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"

        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            has_key = False
            try:
                has_key = bool(get_api_key())
            except SummariserError:
                has_key = False
            self.send_json(
                {
                    "ok": True,
                    "hasApiKey": has_key,
                    "defaultModel": DEFAULT_MODEL,
                    "models": [
                        {"id": model_id, "label": info["label"]}
                        for model_id, info in ALLOWED_MODELS.items()
                    ],
                }
            )
            return

        self.serve_static(path)

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/api/summarize":
            self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json({"error": "Invalid Content-Length header."}, status=HTTPStatus.BAD_REQUEST)
            return

        if content_length <= 0:
            self.send_json({"error": "Request body is empty."}, status=HTTPStatus.BAD_REQUEST)
            return

        if content_length > MAX_UPLOAD_BYTES + (2 * 1024 * 1024):
            self.send_json(
                {"error": f"Request payload exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."},
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return

        body = self.rfile.read(content_length)
        content_type = self.headers.get("Content-Type", "")

        try:
            if "application/json" in content_type.lower():
                data = json.loads(body.decode("utf-8"))
                pasted_text = str(data.get("text") or "")
                model = str(data.get("model") or DEFAULT_MODEL).strip()
                uploaded_file = None
            else:
                fields, uploaded_file = parse_multipart_form(content_type, body)
                pasted_text = fields.get("text", "")
                model = (fields.get("model") or DEFAULT_MODEL).strip()

            parts = build_gemini_parts(pasted_text=pasted_text, uploaded_file=uploaded_file)
            result = call_gemini_generate_content(parts=parts, model=model)
            self.send_json(result, status=HTTPStatus.OK)
        except json.JSONDecodeError:
            self.send_json({"error": "Invalid JSON body."}, status=HTTPStatus.BAD_REQUEST)
        except SummariserError as exc:
            self.send_json({"error": exc.message}, status=exc.status)
        except Exception as exc:  # pragma: no cover - defensive fallback
            self.send_json(
                {"error": f"Unexpected server error: {exc}"},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )


def run_server(host: str | None = None, port: int | None = None) -> None:
    """Start the HTTP server."""
    load_env_files()
    resolved_host = host or os.environ.get("HOST", "0.0.0.0")
    resolved_port = port if port is not None else int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((resolved_host, resolved_port), SummariserHandler)
    print(f"AI Document Summariser running at http://{resolved_host}:{resolved_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
