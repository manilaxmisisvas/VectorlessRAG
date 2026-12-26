<p align="center">
  <img src="frontend/public/nodes.svg" width="72" alt="VLRAG graph logo">
</p>

# VLRAG

**Vectorless retrieval-augmented generation with inspectable document trees.**

VLRAG is a single-user workspace for asking questions across documents. It builds a hierarchy of chapters, sections, and source passages. At query time, a Google ADK agent follows relevant branches, retrieves original evidence, and checks generated claims against that evidence. No embeddings or vector database are required.

[Quick start](#quick-start) · [How retrieval works](#how-retrieval-works) · [Configuration](#configuration) · [Privacy](#privacy) · [Run locally](#run-locally)

## Quick start

You can run VLRAG on your own computer with one terminal. The first setup installs dependencies and builds the interface. After that, go straight to [Run locally](#run-locally).

### 1. Install the prerequisites

| What you need | How to check |
| --- | --- |
| [Python 3.11](https://www.python.org/downloads/) with pip | Windows: `python --version` · macOS/Linux: `python3.11 --version` |
| [Node.js 22](https://nodejs.org/en/download) (22.12 or newer in the 22.x series) and npm | `node --version` and `npm --version` |
| Internet access and your own API key for at least one [model provider](#configuration) | Required for indexing documents and answering questions |
| [Git](https://git-scm.com/downloads) | Optional if you download the ZIP |

SQLite is included with Python. VLRAG creates its local database on first startup. You do not need Docker, a separate database server, or a vector database.

### 2. Download the project

Choose **one** method.

**Download ZIP** — [Download the main branch](https://github.com/manilaxmisisvas/VectorlessRAG/archive/refs/heads/main.zip) or select **Code → Download ZIP** on GitHub. Extract the archive. Open the extracted folder, usually `VectorlessRAG-main`, in your terminal. On Windows, you can right-click inside the folder and select **Open in Terminal**.

**Clone with Git** — Open a terminal in the folder where you want to keep the project and run

```sh
git clone https://github.com/manilaxmisisvas/VectorlessRAG.git
cd VectorlessRAG
```

You are in the **project root** when you can see `README.md`, `backend` and `frontend` together. Run `dir` in PowerShell or `ls` on macOS/Linux to check.

### 3. Install dependencies and build the interface

Run only the block for your operating system. The commands use the virtual environment directly, so activation is optional.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if (!(Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }

Set-Location frontend
npm.cmd ci
npm.cmd run build
Set-Location ..
```

**macOS or Linux**

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r backend/requirements.txt
[ -f backend/.env ] || cp backend/.env.example backend/.env

cd frontend
npm ci
npm run build
cd ..
```

Wait for the build to complete. You should now have `.venv`, `backend/.env` and `frontend/dist/index.html`. If a command fails, resolve the error before continuing.

### 4. Add your API key

Open `backend/.env` in a text editor. For example, create a [Gemini API key](https://aistudio.google.com/apikey) and replace the empty Gemini entry with your own key. The value below is a placeholder.

```dotenv
GEMINI_API_KEY=replace_with_your_own_key
```

You can instead set `OPENROUTER_API_KEY` or `OPENCODE_API_KEY`. Leave unused keys blank and keep the model settings from [the template](backend/.env.example) unless you need to change them. Save the file as `.env`, without a `.txt` extension.

> [!IMPORTANT]
> Keep keys in `backend/.env`. Never put them in frontend code or commit them to Git. Model requests may incur charges. Read [Privacy](#privacy) before uploading private files.

### 5. Start VLRAG

From the project root, run the command block for your system. Keep the terminal open while using the app.

**Windows PowerShell**

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**macOS or Linux**

```bash
cd backend
../.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Wait for `Application startup complete`, then open **[VLRAG in your browser](http://127.0.0.1:8000)**. If the page does not open, check the [health endpoint](http://127.0.0.1:8000/api/health) and [troubleshooting guide](#troubleshooting).

### 6. Check your first answer

1. Create a plain text file named `sample.txt` anywhere on your computer. Paste the following sentence and save it.

   > The community garden opens on Saturday at 9 AM. Volunteers should bring gloves and a water bottle.

2. In **Document Library**, select **Upload**, choose `sample.txt`, and confirm the pending upload.
3. Wait for **Ready**. Open **New chat**, select `sample.txt`, and ask **What should volunteers bring?**
4. The answer should mention **gloves and a water bottle**. Open **Sources** to compare the answer with the original sentence.

Press **Ctrl+C** in the terminal to stop VLRAG. Your documents and conversations stay in `backend/data/`. To start again, repeat only [step 5](#5-start-vlrag).

## Explore a document

1. **Document Library** — Upload a file, monitor extraction and indexing, or resume a stopped job. Start with a short PDF or Markdown file.
2. **Knowledge Trees** — Expand the hierarchy, search titles and summaries, inspect JSON, and open the original text behind a leaf. A source preview is available during indexing.
3. **Chat** — Select one or more documents and ask a question. For example, “Which deadlines changed between these two project plans?” Pin conversations to keep them above recent chats.
4. **Sources and Trace** — Check the passages supporting each claim, see which branches the agent visited, and review whether it found enough evidence.

A question submitted during indexing waits while the chat tab stays open. If a model fails after retrieval, **Retry from sources** can reuse the saved passages. A dislike requests a new traversal and preserves the earlier answer.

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
| Python or npm command missing | Install the prerequisites, reopen your terminal and check the versions. On Windows, try `py -3.11 -m venv .venv` if `python` is unavailable. |
| Linux cannot create the virtual environment | Install the venv package for your Python version, such as `python3.11-venv` on Debian-based systems. |
| Cannot find `requirements.txt` or `package.json` | Start setup in the project root. Run npm commands inside `frontend` and Uvicorn inside `backend`. |
| API key missing or rejected | Check the filename and key in `backend/.env`, save it and restart the backend. Check that your account can access the selected model. |
| Port 8000 already in use | Stop the previous server with **Ctrl+C** before starting another instance. |
| Indexing stopped | Read the status in Document Library. After resolving the issue, select **Resume** to reuse saved batches. |
| HTTP 429 | Check the provider quota and wait for capacity. Reducing parallelism can help with per-minute limits. |
| No verified answer | Inspect **Sources** and **Trace**, narrow the question, or retry from saved evidence. |
| Frontend missing on port 8000 | Run `npm run build` in `frontend`, then restart the backend. |
| Backend unavailable | Check [health](http://127.0.0.1:8000/api/health) and the backend terminal. Interactive API documentation is at [Swagger UI](http://127.0.0.1:8000/docs). |

## Public chat on Vercel

Visitors go straight to chat. An automatic browser cookie connects each visitor to a separate library and chat history. The cookie expires after one year. Anyone using the same browser profile shares that history. Clearing site cookies loses access to the previous workspace and leaves its files on the drive. Delete sensitive documents and chats before clearing cookies.

All visitors use the deployment owner's model quotas and may incur charges. The gateway in `api/gateway.mjs` starts FastAPI in a named Vercel Sandbox called `vlrag` on demand. Its 20-minute sessions can interrupt long requests. Refresh and retry if a session ends while you are working. Unfinished indexing resumes when the visitor returns. The cloud upload limit is 4 MiB per file.

Cloud uploads, SQLite and backups live on the 1 GiB Vercel Drive named `workspace`. They are separate from `backend/data` on your computer. Watch storage and Sandbox usage in the Vercel dashboard. The same model privacy rules apply as in local mode.

### Updating the linked project

1. For a new deployment, set `VLRAG_GATEWAY_TOKEN` to a random 32-byte secret encoded as hex and configure at least one provider key as sensitive **Production** variables in Vercel. The gateway uses the token internally to reach the sandbox. Existing projects keep their variables between deployments.
2. Run `vercel deploy --prod` from the linked project root. The cloud build uses Vite mode `cloud`. Local frontend builds retain the original loopback setup.
3. After the build succeeds and active requests finish, run `vercel sandbox stop vlrag` if the sandbox is running. The next visit loads the new backend code and environment. Python dependency changes also require updating the sandbox environment.

### Provisioning a fresh runtime

For a new linked project, run the following commands once from the project root with the Vercel CLI installed and signed in. The sandbox image must include `uv` and `flock`. The drive and sandbox must be in the same region.

```sh
vercel drives get-or-create workspace --region iad1 --max-size 1GiB
vercel sandbox create --name vlrag --region iad1 --timeout 20m --vcpus 2 --publish-port 8000 --mount workspace:/mnt/workspace --snapshot-expiration none --keep-last-snapshots 1 --keep-last-snapshots-for none
vercel sandbox cp backend/requirements.txt vlrag:/vercel/requirements.txt
vercel sandbox exec vlrag -- sudo install -d -o ubuntu -g ubuntu /mnt/workspace/data
vercel sandbox exec vlrag -- uv venv --python 3.11 /vercel/venv
vercel sandbox exec vlrag -- uv pip install --python /vercel/venv/bin/python -r /vercel/requirements.txt
vercel sandbox exec vlrag -- uv pip install --python /vercel/venv/bin/python opencv-python-headless
vercel sandbox exec vlrag -- uv cache clean
vercel sandbox stop vlrag
```

## Run locally

For everyday use, follow [Start VLRAG](#5-start-vlrag). The backend serves the built frontend on port 8000. After changing frontend code, rebuild it or use the two-terminal development workflow below.

### Terminal 1 - Backend

Open a terminal in the project root. For automatic backend reloads during development, use the command for your platform.

**Windows PowerShell**

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload --reload-include .env --reload-exclude data --no-access-log
```

**macOS or Linux**

```bash
cd backend
../.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload --reload-include .env --reload-exclude data --no-access-log
```

### Terminal 2 - Frontend

Open a second terminal in the project root. Leave the backend running.

```sh
cd frontend
npm run dev
```

If PowerShell blocks `npm.ps1`, use `npm.cmd run dev`. Open [http://127.0.0.1:5173](http://127.0.0.1:5173) for live frontend updates. Vite forwards API calls to port 8000.

### Stop the servers

Press **Ctrl+C** in each running terminal.
