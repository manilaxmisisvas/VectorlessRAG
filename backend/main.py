import asyncio
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import router
from core import (
    Reject,
    cfg,
    data,
    db,
    dump,
    execute,
    guard,
    key,
    log,
    one,
    protect_output,
    rows,
    safe_data,
    workspace,
)
from extract import formats, ocr_available, validate
from indexer import describe, ingest
from protection import screen
from retrieve import corpus, retrieve

tasks = {}
active = set()


def schedule(d):
    if d in tasks:
        raise Reject("Already processing")
    execute("update docs set status='Queued' where id=?", d)
    tasks[d] = asyncio.create_task(ingest(d))
    tasks[d].add_done_callback(lambda _: tasks.pop(d, None))


def initialize_workspace():
    with db() as c:
        c.execute("pragma journal_mode=wal")
        if (
            cfg.enable_automatic_backups
            and c.execute("pragma user_version").fetchone()[0]
        ):
            with sqlite3.connect(workspace.get() / "backup.db") as dest:
                c.backup(dest)
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    for d in rows("select id,status from docs where status!='Ready'"):
        if not d["status"].startswith("Failed") or (
            router.use_backup() and "Gemini daily quota" in d["status"]
        ):
            schedule(d["id"])


@asynccontextmanager
async def lifespan(app):
    initialize_workspace()
    yield
    for t in list(tasks.values()):
        t.cancel()


app = FastAPI(title="VLRAG", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
)


@app.middleware("http")
async def protect(req: Request, nxt):
    origin = req.headers.get("origin")
    if origin and origin not in [
        "http://" + h + ":" + p
        for h in ["localhost", "127.0.0.1"]
        for p in ["5173", "8000"]
    ]:
        return JSONResponse({"detail": "Local requests only"}, 403)
    if (
        int(req.headers.get("content-length", 0))
        > (cfg.max_upload_size_mb + 1) * 1048576
    ):
        return JSONResponse({"detail": "Upload too large"}, 413)
    res = await nxt(req)
    # Cover old chat history, cached trees and source previews, including nested citations.
    if (
        req.url.path.startswith("/api/")
        and res.status_code == 200
        and res.headers.get("content-type", "").startswith("application/json")
        and req.url.path not in ("/api/health", "/api/system/status")
    ):
        content = b"".join([chunk async for chunk in res.body_iterator])
        res = JSONResponse(screen(json.loads(content), safe_data))
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Cache-Control"] = "no-store"
    return res


@app.exception_handler(RequestValidationError)
async def malformed(_, exc):
    return JSONResponse(
        {"detail": "Invalid request. Check field types and length."}, 422
    )


@app.exception_handler(Reject)
async def invalid(_, ex):
    return JSONResponse({"detail": str(ex)}, 422)


def need(r):
    if not r:
        raise HTTPException(404, "Not found")
    return r


@app.get("/api/health")
@app.get("/api/system/status")
def health():
    return dict(
        engine="LLM JSON Tree Navigation",
        backend="Online",
        database="SQLite",
        storage=os.access(data, os.W_OK),
        gemini=bool(key),
        configuration="Configured"
        if key or router.configured()
        else "Set GEMINI_API_KEY in backend/.env, restart, then reprocess documents in the library.",
        model=router.preferred()[1],
        provider=router.preferred()[0],
        provider_order=["Gemini", "OpenRouter", "OpenCode"],
        opencode_configured=bool(router.opencode_token),
        opencode_model=cfg.opencode_model,
        opencode_vision_model=cfg.opencode_vision_model,
        guardrails=[
            "Sensitive data",
            "Personal and private information",
            "Health information",
            "Abusive language",
        ],
        openrouter_configured=bool(router.token),
        backup_models=router.candidates(False),
        backup_vision_models=router.candidates(True),
        ocr=ocr_available(),
        formats=formats,
        **one(
            "select (select count(*) from docs) documents,(select count(*) from trees) trees,(select count(*) from chats) conversations"
        ),
    )


@app.get("/api/documents")
def documents():
    return [describe(r) for r in rows("select * from docs order by created desc")]


@app.post("/api/documents/upload")
async def upload(file: UploadFile):
    b = await file.read(cfg.max_upload_size_mb * 1048576 + 1)
    if len(b) > cfg.max_upload_size_mb * 1048576:
        raise Reject("Upload too large")
    name = guard(file.filename or "")
    try:
        validate(name, b, file.content_type or "")
    except Exception:
        raise Reject("Unsupported, unsafe or mismatched file") from None
    # Indexing tasks and progress are keyed by document ID across all visitors.
    folder = workspace.get()
    prefix = folder.name.encode() if folder != data else b""
    d = hashlib.sha256(prefix + b).hexdigest()
    if one("select id from docs where id=?", d):
        raise Reject("Already in library")
    (folder / d).write_bytes(b)
    execute(
        "insert into docs(id,name,size,created,status) values(?,?,?,?,?)",
        d,
        name,
        len(b),
        time.time(),
        "Queued",
    )
    schedule(d)
    return {"id": d}


@app.get("/api/documents/{d}")
@app.get("/api/documents/{d}/status")
def doc(d: str):
    return describe(need(one("select * from docs where id=?", d)))


@app.delete("/api/documents/{d}")
async def remove(d: str):
    doc(d)
    if d in tasks or active:
        raise Reject("Wait for processing or chat to finish")
    execute("delete from docs where id=?", d)
    (workspace.get() / d).unlink(missing_ok=True)
    return True


@app.post("/api/documents/{d}/reprocess")
async def rebuild(d: str):
    doc(d)
    schedule(d)
    return True


@app.get("/api/documents/{d}/content")
def content(d: str, offset: int = 0):
    if not doc(d)["version"]:
        draft = need(one("select body from drafts where doc=?", d))
        return json.loads(draft["body"])[offset : offset + 30]
    return [
        json.loads(r["body"])
        for r in rows(
            "select body from elements e join trees t on t.id=e.tree join docs d on d.id=t.doc and t.version=d.version where d.id=? order by e.rowid limit 30 offset ?",
            d,
            offset,
        )
    ]


@app.get("/api/documents/{d}/original")
def original(d: str):
    r = doc(d)
    if not r["version"]:
        raise Reject("Original downloads require a completed index.")
    guard(r["name"])
    with db() as c:
        for row in c.execute(
            "select e.body from elements e join trees t on t.id=e.tree where t.doc=? and t.version=?",
            (d, r["version"]),
        ):
            protect_output(json.loads(row[0]))
    return FileResponse(
        workspace.get() / d, filename=r["name"], media_type="application/octet-stream"
    )


@app.get("/api/trees")
@app.get("/api/corpus/tree")
def trees():
    return corpus()


@app.get("/api/documents/{d}/tree")
def tree(d: str):
    document = doc(d)
    complete = one(
        "select body from trees where doc=? order by version desc limit 1", d
    )
    if complete:
        return json.loads(complete["body"])
    draft = one("select body from drafts where doc=?", d)
    if not draft:
        raise Reject(
            "Extraction is still pending. The source outline will be available after extraction."
        )
    # A read-only physical outline, never admitted to the retrieval corpus.
    groups = {}
    from indexer import batches

    elements = json.loads(draft["body"])
    job = one("select parts from jobs where doc=?", d)
    cache = json.loads(job["parts"]) if job else {}
    sections = {}
    for batch in batches(elements):
        k = "section:" + hashlib.sha256(dump(batch).encode()).hexdigest()
        for entry in cache.get(k, {}).get("sections", []):
            for i in entry["elements"]:
                sections[i] = entry
    for e in elements:
        page = e.get("page")
        title = (
            f"Page {page}"
            if page
            else e.get("sheet")
            or e.get("section")
            or f"Elements {e['index'] // 20 * 20 + 1} onwards"
        )
        section = sections.get(e["index"])
        if section:
            title = (
                "Section " + str(section["elements"][0] + 1) + " - " + section["title"]
            )
        parent = groups.setdefault(
            title,
            dict(
                title=title,
                level=1,
                node_type="indexed section" if section else "source",
                node_id="draft." + str(len(groups)),
                children=[],
                summary=section["summary"] if section else "",
                page_start=page,
            ),
        )
        parent["children"].append(
            dict(
                node_id=parent["node_id"] + "." + str(e["index"]),
                title=e["kind"].title() + " " + str(e["index"] + 1),
                summary=e["text"][:140],
                node_type=e["kind"],
                level=2,
                children=[],
                page_start=page,
                original=e,
            )
        )
    return dict(
        preview=True,
        document_id=d,
        title=document["name"],
        level=0,
        node_type="outline",
        node_id="draft",
        summary="Extracted sources",
        children=list(groups.values()),
    )


@app.get("/api/trees/{tid}")
def version(tid: str):
    return json.loads(need(one("select body from trees where id=?", tid))["body"])


@app.get("/api/trees/{tid}/nodes/{nid}")
def node(tid: str, nid: str):
    n = json.loads(
        need(one("select info from nodes where tree=? and id=?", tid, nid))["info"]
    )
    if n["content_reference"]:
        n["original"] = json.loads(
            need(one("select body from elements where id=?", n["content_reference"]))[
                "body"
            ]
        )
    return n


@app.get("/api/conversations")
def chats(q: str = ""):
    return rows(
        "select distinct c.id,c.title,c.updated,c.pinned from chats c left join turns t on c.id=t.chat where c.title like ? or t.question like ? or t.answer like ? order by c.pinned desc,c.updated desc,c.id",
        *(["%" + q[:150] + "%"] * 3),
    )


@app.post("/api/conversations")
def create():
    cid = uuid.uuid4().hex
    execute(
        "insert into chats(id,title,updated) values(?,'New chat',?)", cid, time.time()
    )
    return {"id": cid}


@app.patch("/api/conversations/{cid}/pin")
def pin(cid: str, pinned: bool):
    need(execute("update chats set pinned=? where id=?", int(pinned), cid))
    return {"id": cid, "pinned": pinned}


@app.delete("/api/conversations/{cid}")
async def delete(cid: str):
    if cid in active:
        raise Reject("Stop generation first")
    return execute("delete from chats where id=?", cid)


def decode(t):
    for k in ("claims", "trace", "scope"):
        t[k] = json.loads(t[k])
    return t


@app.get("/api/conversations/{cid}")
@app.get("/api/conversations/{cid}/messages")
def history(cid: str):
    return [
        decode(t)
        for t in rows("select * from turns where chat=? order by created", cid)
    ]


@app.get("/api/retrieval/{mid}")
def retrieval(mid: str):
    return decode(need(one("select * from turns where id=?", mid)))


@app.get("/api/retrieval/{mid}/trace")
def trace(mid: str):
    return retrieval(mid)["trace"]


@app.get("/api/answers/{mid}/citations")
def citations(mid: str):
    return retrieval(mid)["claims"]


@app.post("/api/messages/{mid}/feedback")
def feedback(mid: str, value: int):
    if value not in (-1, 1):
        raise Reject("Invalid feedback")
    return need(execute("update turns set feedback=? where id=?", value, mid))


class Query(BaseModel):
    id: str = Field(pattern="^[a-zA-Z0-9-]{8,64}$")
    chat: str
    question: str = Field(max_length=4000)
    scope: list[str] = Field(default_factory=list, max_length=100)
    retry: str | None = None


async def await_index(req, stage):
    # Snapshot the target documents. Later uploads cannot change this question.
    scope = set(req.scope)
    if router.use_backup():
        for r in rows(
            "select id from docs where status like 'Failed%Gemini daily quota%'"
        ):
            if (not scope or r["id"] in scope) and r["id"] not in tasks:
                schedule(r["id"])
    if not scope:
        scope = {
            r["id"]
            for r in rows(
                "select id from docs where version>0 or status not like 'Failed%'"
            )
        }
    if not scope:
        failed = one(
            "select status from docs where status like 'Failed%' order by created desc limit 1"
        )
        if failed:
            raise Reject(failed["status"] + " Use Resume in the document library.")
        raise Reject("Upload a document to get started.")
    if len(scope) > cfg.max_documents_per_query:
        raise Reject("Choose fewer documents.")
    req.scope = sorted(scope)
    last = None
    while True:
        docs = {r["id"]: describe(r) for r in rows("select * from docs")}
        pending = []
        for d in req.scope:
            if d not in docs:
                raise Reject("A selected document was removed. Update your selection.")
            r = docs[d]
            if r["version"]:
                continue
            if r["status"].startswith("Failed"):
                raise Reject(
                    r["status"]
                    + " Resume in Document library, then resend your question."
                )
            progress = r.get("progress", {})
            suffix = f" ({progress['percent']}%)" if progress else ""
            pending.append(r["status"] + suffix)
        if not pending:
            return
        message = f"Question queued for {len(pending)} document(s) - " + next(
            (p for p in pending if p != "Queued"), pending[0]
        )
        if message != last:
            stage(message)
            last = message
        await asyncio.sleep(2)


async def answer(req, stage):
    req.question = guard(req.question)
    chat = need(one("select * from chats where id=?", req.chat))
    if one("select id from turns where id=? and chat=?", req.id, req.chat):
        return screen(retrieval(req.id), safe_data)
    if req.chat in active:
        raise Reject("Conversation busy")
    prev = retrieval(req.retry) if req.retry else None
    if prev:
        if prev["chat"] != req.chat or prev["question"] != req.question:
            raise Reject("Retry mismatch")
        req.scope = prev["scope"]
    active.add(req.chat)
    try:
        await await_index(req, stage)
        async with asyncio.timeout(240):
            text, claims, path, memory = await retrieve(req, chat, stage, prev)
            protect_output([text, claims])
            memory = safe_data(memory)
            path = screen(path, safe_data)
        with db() as c:
            now = time.time()
            c.execute(
                "insert into turns values(?,?,?,?,?,?,?,0,?,?)",
                (
                    req.id,
                    req.chat,
                    req.question,
                    dump(req.scope),
                    text,
                    dump(path),
                    dump(claims),
                    now,
                    req.retry,
                ),
            )
            c.execute(
                "update chats set updated=?,memory=?,title=case when title='New chat' then ? else title end where id=?",
                (now, memory, req.question[:55], req.chat),
            )
        return retrieval(req.id)
    finally:
        active.discard(req.chat)


@app.post("/api/chat")
async def chat(req: Query):
    return await answer(req, lambda s: None)


@app.post("/api/chat/stream")
async def stream(req: Query):
    async def events():
        q = asyncio.Queue()

        async def work():
            try:
                result = await answer(
                    req, lambda s: q.put_nowait({"stage": safe_data(s)})
                )
                protect_output(result["answer"])
                q.put_nowait({"stage": "Displaying verified response"})
                for i in range(0, len(result["answer"]), 64):
                    q.put_nowait({"delta": result["answer"][i : i + 64]})
                q.put_nowait({"done": result["id"]})
            except Exception as ex:
                log("chat_error", error=type(ex).__name__)
                q.put_nowait(
                    {
                        "error": str(ex)
                        if isinstance(ex, Reject)
                        else "Request failed or timed out."
                    }
                )

        task = asyncio.create_task(work())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), 10)
                except asyncio.TimeoutError:
                    event = {"heartbeat": True}
                yield "data: " + dump(event) + "\n\n"
                if "done" in event or "error" in event:
                    break
        finally:
            task.cancel()

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


if Path("../frontend/dist").exists():
    app.mount("/", StaticFiles(directory="../frontend/dist", html=True))
