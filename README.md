<p align="center">
  <img src="frontend/public/nodes.svg" width="72" alt="VLRAG graph logo">
</p>

# VLRAG

**Vectorless retrieval-augmented generation with inspectable document trees.**

VLRAG is a single-user workspace for asking questions across documents. It builds a hierarchy of chapters, sections, and source passages. At query time, a Google ADK agent follows relevant branches, retrieves original evidence, and checks generated claims against that evidence. No embeddings or vector database are required.

[Quick start](#quick-start) · [How retrieval works](#how-retrieval-works) · [Configuration](#configuration) · [Privacy](#privacy) · [Run locally](#run-locally)

## Explore a document

1. **Document Library** — Upload a file, monitor extraction and indexing, or resume a stopped job. Start with a short PDF or Markdown file.
2. **Knowledge Trees** — Expand the hierarchy, search titles and summaries, inspect JSON, and open the original text behind a leaf. A source preview is available during indexing.
3. **Chat** — Select one or more documents and ask a question. For example, “Which deadlines changed between these two project plans?” Pin conversations to keep them above recent chats.
4. **Sources and Trace** — Check the passages supporting each claim, see which branches the agent visited, and review whether it found enough evidence.

A question submitted during indexing waits while the chat tab stays open. If a model fails after retrieval, **Retry from sources** can reuse the saved passages. A dislike requests a new traversal and preserves the earlier answer.

## Quick start

The commands below use Windows PowerShell, Python 3.11, Node.js 22.12 or later in the 22.x line, npm, and Git. You need at least one configured model provider for indexing and chat.

```powershell
git clone https://github.com/manilaxmisisvas/VectorlessRAG.git
Set-Location VectorlessRAG

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if (!(Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }

Set-Location frontend
npm ci
npm run build
Set-Location ..
```

Open `backend/.env` in an editor and set your API key. For Gemini, use `GEMINI_API_KEY`. Leave unused provider keys blank. The [environment template](backend/.env.example) lists the available settings.

Start the [backend](#terminal-1--backend) and open [VLRAG on port 8000](http://127.0.0.1:8000). The backend serves the built frontend and applies database migrations at startup. A second terminal is only needed for frontend development.

## How retrieval works

```mermaid
flowchart TD
    A[Uploaded file] --> B[Local extraction and screening]
    B --> C[Original elements and source references]
    C --> D[Model-generated document hierarchy]
    D --> E[(Versioned SQLite trees)]
    Q[Question and document selection] --> F[ADK tree navigator]
    E --> F
    F --> G[Selected source elements]
    C --> G
    G --> H{Enough evidence?}
    H -->|Explore further within budget| F
    H -->|Yes| I[Generate and verify claims]
    H -->|Budget reached| J[Report limitations]
    I --> K[Answer, citations and retrieval trace]
```

The design draws on [PageIndex](https://github.com/stephen-taipei/pageindex). Summaries guide navigation. Leaf references let the backend fetch source text and check quotations. If a provider cannot produce an answer, the app may show labeled excerpts or report insufficient evidence. A matched quotation alone cannot guarantee that an interpretation is correct.

| Component | Implementation |
| --- | --- |
| Interface | [React, TypeScript, Vite and Tailwind CSS](frontend/src) |
| API and streaming | [FastAPI and server-sent events](backend/main.py) |
| Ingestion | [Format-specific parsers and local OCR](backend/extract.py) |
| Indexing | [Versioned JSON trees and resumable batches](backend/indexer.py) |
| Reasoning | [Google ADK agents](backend/agents.py) and [bounded navigation](backend/retrieve.py) |
| Storage | [SQLite schema](backend/schema.sql), Alembic migrations and local files |
| Guardrails | [Local text screening](backend/protection.py) and source validation |

### Supported inputs

- **Documents** — PDF, DOCX, PPTX, Markdown, HTML, RTF and plain text
- **Tables and data** — XLSX, CSV, TSV, JSON, JSONL, XML, YAML, TOML and INI
- **Images** — PNG, JPEG, WebP, TIFF, BMP and GIF
- **Source files** — Python, JavaScript, TypeScript, Java, C, C++, Go, Rust, SQL, shell scripts and more

Convert legacy DOC, PPT and XLS files before upload. Encrypted PDFs are unsupported. OCR, table extraction and visual interpretation can miss details, especially in complex layouts.

## Configuration

VLRAG tries configured providers in order. Each provider has separate credentials and availability limits.

| Priority | Provider | Key in `backend/.env` |
| --- | --- | --- |
| 1 | [Google Gemini](https://aistudio.google.com/apikey) | `GEMINI_API_KEY` |
| 2 | [OpenRouter](https://openrouter.ai/keys) | `OPENROUTER_API_KEY` |
| 3 | [OpenCode Console](https://opencode.ai/docs/console/models/) | `OPENCODE_API_KEY` |

OpenRouter and OpenCode use free model routes. Availability can change, and several providers may be rate-limited at once. Gemini usage may incur charges. Privacy and safety rejections stop processing. The status panel shows configuration and the preferred route, not a live quota guarantee.

| Setting | Default | Purpose |
| --- | --- | --- |
| `MAX_UPLOAD_SIZE_MB` | 30 | Per-file upload limit |
| `INDEX_PARALLELISM` | 3 | Concurrent indexing requests. Lower to 1 for limited quotas. |
| `TREE_BUILD_TIMEOUT_SECONDS` | 3600 | Maximum time per indexing attempt |
| `LLM_TIMEOUT_SECONDS` | 120 | Model request timeout ceiling |
| `MAX_LLM_CALLS_PER_QUERY` | 20 | Per-question model call budget |
| `ANALYZE_ALL_VISUALS` | false | Include small embedded images on text-rich PDF pages |

## Privacy

> [!IMPORTANT]
> VLRAG stores data locally but uses external models. Approved document content, images, questions and relevant conversation history may reach each configured provider. Only upload material you are authorized to share.

- Keep the server on loopback. The application has no authentication and is intended for one user.
- Keep `backend/.env` and `backend/data/` private. Original files, SQLite databases, sessions and backups are unencrypted.
- Local filters check for credentials, personal and health information, abusive language and prompt injection. Tesseract or RapidOCR screens images before cloud processing. These checks can miss sensitive content or flag benign text.
- Deleting a file does not erase previously saved excerpts, ADK events or backups. Back up the entire data directory with the server stopped before changing machines or restoring data.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| Indexing stopped | Read the status in Document Library. After resolving the issue, select **Resume** to reuse saved batches. |
| HTTP 429 | Check the provider quota and wait for capacity. Reducing parallelism can help with per-minute limits. |
| No verified answer | Inspect **Sources** and **Trace**, narrow the question, or retry from saved evidence. |
| Frontend missing on port 8000 | Run `npm run build` in `frontend`, then restart the backend. |
| Backend unavailable | Check [health](http://127.0.0.1:8000/api/health) and the backend terminal. Interactive API documentation is at [Swagger UI](http://127.0.0.1:8000/docs). |

## Run locally

Start each terminal in the cloned repository root. Complete [Quick start](#quick-start) before the first run.

### Terminal 1 — Backend

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload --reload-include .env --reload-exclude data --no-access-log
```

Wait for `Application startup complete`. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) to use the built interface.

### Terminal 2 — Frontend

For live frontend development, keep the backend running and open a second terminal.

```powershell
Set-Location frontend
npm run dev
```

Open [http://127.0.0.1:5173](http://127.0.0.1:5173). Vite forwards API requests to the backend on port 8000.

### Stop the servers

Press **Ctrl+C** in each running terminal.
