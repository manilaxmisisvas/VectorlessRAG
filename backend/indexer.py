import asyncio
import hashlib
import json
import time

from agents import Outline, Run, Summary, Visual
from core import Reject, cfg, db, dump, execute, log, one, safe_data, workspace
from extract import extract


class Node(Summary):
    node_id: str
    document_id: str
    parent_node_id: str | None
    node_type: str
    level: int
    child_node_ids: list[str]
    source_references: dict
    element_references: list[str]
    content_reference: str | None
    page_start: int | None
    page_end: int | None
    metadata: dict
    children: list["Node"]


def make_tree(doc, tid, root):
    def build(item, parent, level, path):
        summary, kids, el = item
        if level > cfg.max_tree_depth:
            raise Reject("Tree depth limit")
        nid = tid + "." + path
        # Numeric paths like version 1 plus .0.0.0 look like IPv4 addresses
        # to the privacy filter. Keep the root .0 and label child segments.
        children = [
            build(k, nid, level + 1, path + ".n" + str(i)) for i, k in enumerate(kids)
        ]
        refs = (
            [tid + ":" + str(el["index"])]
            if el
            else [r for k in children for r in k.element_references]
        )
        pages = (
            [el.get("page")]
            if el
            else [n for k in children for n in (k.page_start, k.page_end) if n]
        )
        return Node(
            **summary.model_dump(),
            node_id=nid,
            document_id=doc["id"],
            level=level,
            parent_node_id=parent,
            node_type=el["kind"]
            if el
            else "document"
            if not level
            else "chapter"
            if kids[0][1]
            else "section",
            children=children,
            child_node_ids=[k.node_id for k in children],
            element_references=refs,
            content_reference=refs[0] if el else None,
            source_references=dict(filename=doc["name"], tree=tid),
            metadata={k: v for k, v in (el or {}).items() if k != "text"},
            page_start=min(pages, default=None),
            page_end=max(pages, default=None),
        )

    return build(root, None, 0, "0")


lock = asyncio.Semaphore(1)


progress = {}


def describe(doc):
    current = progress.get(doc["id"])
    if current and doc["status"] == current["stage"]:
        eta = current["eta"]
        doc["progress"] = {
            "percent": current["percent"],
            "seconds": max(1, round(eta - time.monotonic())) if eta else None,
        }
    return doc


def batches(elements):
    result = []
    batch = []
    size = 0
    for el in elements:
        n = len(dump(el))
        if batch and (size + n > 16000 or len(batch) >= 16):
            result.append(batch)
            batch = []
            size = 0
        batch.append(el)
        size += n
    if batch:
        result.append(batch)
    return result


async def parallel(items, fn, concurrency=3):
    # Cancel and drain siblings before publishing a failed job.
    limit = asyncio.Semaphore(min(cfg.index_parallelism, concurrency))

    async def work(item):
        async with limit:
            return await fn(item)

    tasks = [asyncio.create_task(work(item)) for item in items]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def ingest(d):
    async with lock:
        doc = one("select * from docs where id=?", d)
        if not doc:
            return
        start = time.monotonic()

        def status(stage, percent=0, seconds=None):
            if not execute("update docs set status=? where id=?", stage, d):
                raise asyncio.CancelledError()
            progress[d] = dict(
                stage=stage,
                percent=percent,
                eta=time.monotonic() + seconds if seconds else None,
            )
            log("processing", doc=d, status=stage, percent=percent)

        try:
            async with asyncio.timeout(cfg.tree_build_timeout_seconds):
                job = one("select parts from jobs where doc=?", d)
                cache = json.loads(job["parts"]) if job else {}
                if (
                    job
                    and any(k.startswith("section:") for k in cache)
                    and "extraction" not in cache
                ):
                    cache["rate_limited"] = True
                prior = one("select body from drafts where doc=?", d)
                saved = json.loads(prior["body"]) if prior else []
                policy = [cfg.enable_ocr, cfg.analyze_all_visuals]
                # A completed extraction survives transient failures in later phases.
                resume = bool(saved) and (
                    cache.get("extraction") == policy
                    or (
                        "extraction" not in cache
                        and any(k.startswith("section:") for k in cache)
                        and all(e["kind"] != "image" or e.get("origin") for e in saved)
                    )
                )
                if resume:
                    els, images = saved, {}
                    status("Restoring extracted content", 30)
                else:
                    status("Extracting", 2)
                    loop = asyncio.get_running_loop()
                    extracting = True

                    def page_update(page, count, elements, visuals):
                        if not extracting:
                            return
                        estimate = (time.monotonic() - start) * (count - page) / page
                        remaining_calls = (elements / 9 + visuals) * count / page
                        status(
                            f"Extracting page {page}/{count}",
                            2 + round(8 * page / count),
                            estimate
                            + 25 * remaining_calls / min(3, cfg.index_parallelism)
                            + 45,
                        )

                    def on_page(*args):
                        if args[0] == args[1] or args[0] % max(1, args[1] // 50) == 0:
                            loop.call_soon_threadsafe(page_update, *args)

                    try:
                        els, images = await asyncio.to_thread(
                            extract, workspace.get() / d, doc["name"], on_page
                        )
                    finally:
                        extracting = False
                # Preserve the original file locally, but never submit flagged lines.
                from protection import screen

                els = screen(els, safe_data)
                if not any(
                    e["kind"] == "image"
                    or e["text"]
                    .replace("[redacted]", "")
                    .replace("[instruction removed]", "")
                    .strip()
                    for e in els
                ):
                    raise Reject("No content remains after privacy screening.")
                visual_count = sum(e["kind"] == "image" for e in els)
                with db() as c:
                    prior = c.execute(
                        "select body from drafts where doc=?", (d,)
                    ).fetchone()
                    if prior:
                        # Older releases keyed visual checkpoints by element offset.
                        old = json.loads(prior[0])
                        for i in images:
                            legacy = "img" + str(i)
                            if legacy in cache and i < len(old) and old[i] == els[i]:
                                cache[legacy + ":" + str(els[i].get("page"))] = cache[
                                    legacy
                                ]
                    c.execute(
                        "insert or replace into drafts values(?,?)", (d, dump(els))
                    )
                    if not doc["version"]:
                        c.execute(
                            "update docs set stats=? where id=?",
                            (
                                dump(
                                    dict(
                                        elements=len(els),
                                        visuals=visual_count,
                                        pages=max(
                                            (e.get("page", 0) for e in els), default=0
                                        ),
                                    )
                                ),
                                d,
                            ),
                        )
                version = doc["version"] + 1
                tid = d[:16] + "-" + str(version)
                run = Run(d, 600)

                def pause():
                    current = progress.get(d, {})
                    stage = current.get("stage", "Indexing").split(" | ")[0]
                    status(
                        stage + " | OpenRouter rate limit, retrying in about a minute",
                        current.get("percent", 0),
                        62,
                    )

                run.on_pause = pause

                def save(k, v):
                    cache[k] = v.model_dump()
                    execute("insert or replace into jobs values(?,?)", d, dump(cache))

                def fingerprint(v):
                    return hashlib.sha256(dump(v).encode()).hexdigest()

                workers = (
                    1 if cache.get("rate_limited") else min(cfg.index_parallelism, 3)
                )

                def meter(label, total, base, weight, future):
                    done = 0
                    elapsed = []

                    def tick(duration=None):
                        nonlocal done
                        if duration is not None:
                            done += 1
                            if duration > 0:
                                elapsed.append(duration)
                        average = sum(elapsed) / len(elapsed) if elapsed else 25
                        remaining = (total - done + workers - 1) // workers
                        status(
                            f"{label} {done}/{total}",
                            base + round(weight * done / total),
                            average * remaining + future,
                        )

                    tick()
                    return tick

                if images:
                    tick = meter(
                        "Reading visuals",
                        len(images),
                        10,
                        20,
                        25 * ((len(batches(els)) + workers - 1) // workers + 2),
                    )

                    async def vision(i):
                        k = "img" + str(i) + ":" + str(els[i].get("page"))
                        duration = 0
                        if k not in cache:
                            t = time.monotonic()
                            save(
                                k,
                                await run.ask(
                                    "Vision",
                                    "Transcribe visible text separately from visual interpretation. Include charts, labels and relationships.",
                                    Visual,
                                    {"page": els[i]["page"]},
                                    images[i],
                                ),
                            )
                            duration = time.monotonic() - t
                        els[i]["text"] = dump(cache[k])
                        els[i]["origin"] = "Model vision, unverified"
                        tick(duration)

                    await parallel(list(images), vision, workers)
                    execute("update drafts set body=? where doc=?", dump(els), d)
                cache["extraction"] = policy
                execute("insert or replace into jobs values(?,?)", d, dump(cache))
                groups = batches(els)
                tick = meter(
                    "Indexing sections",
                    len(groups),
                    30 if images or resume else 10,
                    55 if images or resume else 75,
                    45,
                )

                async def build(g):
                    k = "section:" + fingerprint(g)
                    ids = [e["index"] for e in g]
                    started = time.monotonic()
                    cached = k in cache
                    for attempt in range(2):
                        outline = (
                            Outline.model_validate(cache[k])
                            if k in cache
                            else await run.ask(
                                "Builder",
                                "Infer meaningful sections following headings and topics. Each section must list original integer element indices in order. Cover every index exactly once. Keep summaries under 60 words and lists short.",
                                Outline,
                                g,
                            )
                        )
                        if (
                            all(s.elements for s in outline.sections)
                            and [i for s in outline.sections for i in s.elements] == ids
                        ):
                            break
                        cache.pop(k, None)
                    else:
                        raise Reject("Incomplete source mapping. Resume to retry.")
                    if not cached:
                        save(k, outline)
                    tick(0 if cached else time.monotonic() - started)
                    return outline

                outlines = await parallel(groups, build, workers)
                branches = []
                for outline in outlines:
                    for s in outline.sections:
                        leaves = []
                        for i in s.elements:
                            e = els[i]
                            snippet = safe_data(e["text"])[:220]
                            leaves.append(
                                (
                                    Summary(
                                        title=e.get("section") or snippet[:65],
                                        summary=snippet,
                                        entities=[],
                                        facts=[],
                                        relationships=[],
                                    ),
                                    [],
                                    e,
                                )
                            )
                        branches.append((Summary(**s.model_dump()), leaves, None))

                import router

                # On a constrained route use extractive aggregation of validated
                # section summaries. No substitute is allowed for a missing section.
                aggregate = router.use_backup() and cache.get("rate_limited", False)

                async def merge(items):
                    payload = [[s.title, s.summary] for s, _, _ in items]
                    k = "summary:" + fingerprint(payload)
                    if aggregate and k not in cache:
                        labels = [s.title.strip() for s, _, _ in items]
                        if not all(labels) or not all(
                            s.summary.strip() for s, _, _ in items
                        ):
                            raise Reject(
                                "Missing section description. Resume indexing."
                            )

                        def collect(field):
                            return list(
                                dict.fromkeys(
                                    v for s, _, _ in items for v in getattr(s, field)
                                )
                            )[:20]

                        title = (
                            doc["name"]
                            if items is branches
                            else labels[0][:65]
                            + (" ... " + labels[-1][:65] if len(labels) > 1 else "")
                        )
                        excerpts = [
                            s.title + ": " + s.summary[: max(75, 900 // len(items))]
                            for s, _, _ in items
                        ]
                        return (
                            Summary(
                                title=title,
                                summary=" | ".join(excerpts),
                                entities=collect("entities"),
                                facts=collect("facts"),
                                relationships=collect("relationships"),
                            ),
                            items,
                            None,
                        )
                    if k not in cache:
                        save(
                            k,
                            await run.ask(
                                "Summarizer",
                                "Summarize related sections as a chapter or document. Capture important facts and relationships. Keep lists brief.",
                                Summary,
                                payload,
                            ),
                        )
                    return Summary.model_validate(cache[k]), items, None

                while len(branches) > 12:
                    status("Summarizing chapters", 88, 55)
                    branches = await parallel(
                        [branches[i : i + 12] for i in range(0, len(branches), 12)],
                        merge,
                        workers,
                    )
                status("Summarizing document", 95, 25)
                root = make_tree(doc, tid, await merge(branches))
                status("Validating and saving", 99, 2)
                if aggregate:

                    def mark(n):
                        if n.node_type in ("chapter", "document"):
                            n.metadata["summary_method"] = (
                                "Extractive rollup of model-generated child summaries"
                            )
                        for child in n.children:
                            mark(child)

                    mark(root)
                if root.element_references != [
                    tid + ":" + str(i) for i in range(len(els))
                ]:
                    raise Reject("Incomplete index")
                with db() as c:
                    c.execute(
                        "insert into trees values(?,?,?,?,?)",
                        (tid, d, version, root.model_dump_json(), root.summary),
                    )
                    c.executemany(
                        "insert into elements values(?,?,?)",
                        [
                            (r, tid, dump(e))
                            for r, e in zip(root.element_references, els)
                        ],
                    )

                    def persist(n):
                        c.execute(
                            "insert into nodes values(?,?,?,?)",
                            (
                                n.node_id,
                                tid,
                                n.parent_node_id,
                                n.model_dump_json(exclude={"children"}),
                            ),
                        )
                        return 1 + sum(persist(x) for x in n.children)

                    count = persist(root)
                    c.execute(
                        "update docs set version=?,status='Ready',stats=? where id=?",
                        (
                            version,
                            dump(
                                dict(
                                    elements=len(els),
                                    nodes=count,
                                    summaries="section rollup"
                                    if aggregate
                                    else "generated",
                                    pages=root.page_end,
                                    visuals=visual_count,
                                )
                            ),
                            d,
                        ),
                    )
                    c.execute("delete from jobs where doc=?", (d,))
                    c.execute("delete from drafts where doc=?", (d,))
                log("indexed", tree=tid, seconds=time.monotonic() - start)
        except TimeoutError:
            status("Failed - indexing deadline reached. Resume from saved progress.")
        except Exception as ex:
            if isinstance(ex, Reject) and "quota" in str(ex).lower():
                cache["rate_limited"] = True
                execute("insert or replace into jobs values(?,?)", d, dump(cache))
            status(
                "Failed · " + (str(ex) if isinstance(ex, Reject) else type(ex).__name__)
            )

        finally:
            progress.pop(d, None)
