# AI Document Summariser

A lightweight web app that summarizes pasted text or uploaded documents into short bullet points using the Gemini API (`gemini-3.5-flash-lite` by default, or `gemini-4-hydrogen`).

## Features

- Paste text directly or upload documents (`.txt`, `.md`, `.pdf`, `.docx`, `.csv`, `.json`, `.html`, `.xml`, `.png`, `.jpg`, `.webp`)
- Fast bullet-point summaries via `gemini-3.5-flash-lite` or `gemini-4-hydrogen`
- Zero external dependencies (uses Python 3.10+ standard library)
- Reads `GEMINI_API_KEY` from `.env` or `GEMINI_API_KEY.env`

## Running Locally

1. Ensure `GEMINI_API_KEY=...` is set in `.env` or `GEMINI_API_KEY.env` in the project root.
2. Start the server:

```powershell
python server.py
```

3. Open http://127.0.0.1:8000 in your browser.

## Deploying on Render (Free Web Service)

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `python server.py`
- **Health Check Path:** `/api/health`
- **Environment Variable:** Set `GEMINI_API_KEY` in Render's Environment settings (do not commit `.env`).

