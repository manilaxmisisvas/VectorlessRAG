import json
import re
import time

from agents import Answer, Check, Choice, Evaluation, Intent, Run
from core import Reject, cfg, guard, log, one, rows, safe_data


def corpus():
    return rows("""select d.id,d.name,d.created,d.status,d.version,t.summary,t.id as tree,t.id||'.0' as node_id
 from docs d join trees t on d.id=t.doc and d.version=t.version order by d.created desc""")


async def retrieve(req, chat, stage, previous):
    start = time.monotonic()
    run = Run(req.chat, cfg.max_llm_calls_per_query)
    roots = [r for r in corpus() if not req.scope or r["id"] in req.scope]
    if not roots or req.scope and len(roots) != len(set(req.scope)):
        raise Reject("Choose indexed documents or wait for processing.")
    if len(roots) > cfg.max_documents_per_query:
        raise Reject("Select fewer documents.")
    stage("Understanding your question")
    if (
        previous
        and previous["feedback"] != -1
        and previous["trace"].get("evidence")
        and (
            previous["trace"].get("generation_error")
            or previous["trace"].get("response_mode") == "excerpts"
        )
    ):
        stage("Rechecking saved sources")
        saved = restore_evidence(previous, req.scope)
        if saved:
            trace = {
                **previous["trace"],
                "reused_from": previous["id"],
                "alternative": False,
            }
            for field in ("generation_error", "response_mode"):
                trace.pop(field, None)
            return await compose(
                req,
                stage,
                run,
                saved,
                trace,
                previous["trace"]["query"],
                chat["memory"],
                start,
                False,
            )
    history = rows(
        "select question,answer from turns where chat=? order by created desc limit 4",
        req.chat,
    )
    if not history and not chat["memory"]:
        intent = Intent(standalone_question=req.question, memory=req.question)
    else:
        intent = await run.ask(
            "Orchestrator",
            "Resolve follow-ups to a standalone question. Update brief conversation memory including this question. Prior answers are context only.",
            Intent,
            dict(
                memory=chat["memory"],
                history=[[x["question"], x["answer"][:900]] for x in history],
                question=req.question,
            ),
        )
    query = guard(intent.standalone_question)
    avoid = set()
    if previous:
        avoid = {s["node"] for c in previous["claims"] for s in c["sources"]}
    trace = {"steps": [], "query": query, "alternative": bool(previous)}
    evidence = {}
    visited = set()
    front = roots
    gap = ""
    stage("Inspecting document knowledge trees")
    for depth in range(cfg.max_tree_navigation_iterations):
        if not front or run.left < 5 or len(visited) >= cfg.max_visited_nodes:
            break
        candidates = front[:40]
        front = front[40:]
        options = {str(i): n for i, n in enumerate(candidates)}

        def inspect_branch(index: str) -> dict:
            """Inspect additional metadata for one listed candidate index."""
            n = options.get(index, {})
            return {
                "facts": [safe_data(v) for v in n.get("facts", [])[:6]],
                "entities": [safe_data(v) for v in n.get("entities", [])[:8]],
                "type": n.get("node_type", "document"),
            }

        if (
            visited
            and len(options) <= 3
            and all(n.get("node_type") == "chapter" for n in candidates)
        ):
            selection = Choice(ids=list(options))
        elif len(options) == 1 and not visited:
            selection = Choice(ids=["0"])
        else:
            selection = await run.ask(
                "Navigator",
                "Return only the exact string keys of up to four relevant candidates. Never output titles, descriptions or explanations. Include multiple sources for comparisons. Prefer unexplored alternatives on retry. Optionally use inspect_branch for detail. Return empty ids if irrelevant.",
                Choice,
                dict(
                    query=query,
                    missing=gap,
                    retry=bool(previous),
                    candidates={
                        i: [
                            n.get("title", n.get("name")),
                            n["summary"][:480],
                            n["node_id"] in avoid,
                        ]
                        for i, n in options.items()
                    },
                ),
                tool=inspect_branch,
            )
        if not set(selection.ids) <= options.keys():
            valid = [idx for idx in selection.ids if idx in options]
            if not valid:
                raise Reject("No valid branch selected. Please retry the question.")
            selection = Choice(ids=valid)
        chosen = list(dict.fromkeys(selection.ids))[
            : cfg.max_visited_nodes - len(visited)
        ]
        step = {
            "candidates": [
                dict(
                    id=n["node_id"],
                    parent=n.get("parent_node_id"),
                    title=n.get("title", n.get("name")),
                    selected=i in chosen,
                )
                for i, n in options.items()
            ]
        }
        trace["steps"].append(step)
        stage(f"Navigating {len(chosen)} selected branches")
        children = []
        before = len(evidence)
        for i in chosen:
            n = options[i]
            nid = n["node_id"]
            if nid in visited:
                continue
            visited.add(nid)
            if n.get("content_reference"):
                if len(evidence) >= cfg.max_evidence_items:
                    continue
                stage("Retrieving original evidence")
                ref = n["content_reference"]
                el = json.loads(
                    one(
                        "select body from elements where id=? and tree=?",
                        ref,
                        n["source_references"]["tree"],
                    )["body"]
                )
                if (
                    sum(len(v["text"]) for v in evidence.values()) + len(el["text"])
                    > cfg.max_context_tokens * 2
                ):
                    continue
                eid = "E" + str(len(evidence) + 1)
                evidence[eid] = dict(
                    **el,
                    node=nid,
                    element=ref,
                    document=n["document_id"],
                    **n["source_references"],
                )
            elif n.get("level", 0) < cfg.max_tree_depth:
                children.extend(
                    json.loads(x["info"])
                    for x in rows("select info from nodes where parent=?", nid)
                )
        front = (
            children
            + front
            + [
                n
                for i, n in options.items()
                if i not in chosen and gap and n["node_id"] not in visited
            ]
        )
        if not chosen:
            continue
        if len(evidence) > before:
            stage("Evaluating evidence")
            material = {
                i: [v["filename"], v.get("origin", v["kind"]), safe_data(v["text"])]
                for i, v in evidence.items()
            }
            try:
                verdict = await run.ask(
                    "Evaluator",
                    "Determine complete support, missing information and conflicts. Treat generated visual descriptions as uncertain.",
                    Evaluation,
                    [query, material],
                )
            except Reject as exc:
                if not str(exc).startswith(
                    (
                        "OpenRouter ",
                        "Free OpenRouter",
                        "Daily free OpenRouter",
                        "OpenCode ",
                    )
                ) or "safety" in str(exc):
                    raise
                trace["generation_error"] = "Free provider unavailable"
                step["evaluation"] = {
                    "sufficient": False,
                    "missing": "Evaluation unavailable",
                }
                break
            step["evaluation"] = verdict.model_dump()
            if verdict.sufficient:
                break
            gap = verdict.missing or "Seek corroboration"
            for old in trace["steps"]:
                for b in old["candidates"]:
                    if (
                        not b["selected"]
                        and b["id"] not in visited
                        and not any(x["node_id"] == b["id"] for x in front)
                    ):
                        front.append(
                            json.loads(
                                one("select info from nodes where id=?", b["id"])[
                                    "info"
                                ]
                            )
                        )
    trace["visited_count"] = len(visited)
    return await compose(
        req,
        stage,
        run,
        evidence,
        trace,
        query,
        intent.memory,
        start,
        bool(evidence and not trace.get("generation_error") and verdict.sufficient),
    )


def restore_evidence(previous, scope):
    saved = {}
    for eid, nid in previous["trace"]["evidence"].items():
        row = one(
            "select n.info,t.doc,t.id as tree from nodes n join trees t on n.tree=t.id where n.id=?",
            nid,
        )
        if not row or row["doc"] not in scope:
            return {}
        n = json.loads(row["info"])
        ref = n["content_reference"]
        el = one("select body from elements where tree=? and id=?", row["tree"], ref)
        if not el:
            return {}
        saved[eid] = dict(
            **json.loads(el["body"]),
            node=nid,
            document=row["doc"],
            element=ref,
            **n["source_references"],
        )
    return saved


def quote_in_source(quote, source):
    # Restore the exact original whitespace for excerpts spanning PDF line breaks.
    if not quote.strip() or len(quote) > 2500:
        return None
    if quote in source:
        return quote
    pattern = r"\s+".join(re.escape(word) for word in quote.split())
    m = re.search(pattern, source)
    return m.group() if m else None


def source_excerpts(query, evidence):
    # Rank sentences only inside the passages selected by the tree navigator.
    ignore = set(
        "a an about all and are as at be by can do does for from give has have how i in is it its me of on or please tell that the their this to what when where which who why with you document pdf".split()
    )

    def words(t):
        return set(re.findall(r"\w+", t.casefold())) - ignore

    terms = words(query)
    options = []
    for eid, v in evidence.items():
        if v["kind"] not in ("paragraph", "ocr"):
            continue
        for part in re.split(r"(?<=[.!?])\s+|\n{2,}", v["text"]):
            sentence = part.strip()[:550]
            if len(sentence) < 30 or any(
                t in sentence for t in ("[", "]", "<", ">", chr(96))
            ):
                continue
            try:
                if guard(sentence) != sentence.strip():
                    continue
            except Reject:
                continue
            overlap = terms & words(sentence)
            options.append((len(overlap), eid, sentence))
    chosen = []
    seen = set()
    for score, eid, sentence in sorted(options, key=lambda x: -x[0]):
        if eid in seen:
            continue
        seen.add(eid)
        chosen.append(
            dict(
                text="> " + sentence.replace("\n", "\n> "),
                kind="excerpt",
                sources=[
                    dict(
                        id=eid,
                        quote=sentence,
                        **{k: v for k, v in evidence[eid].items() if k != "text"},
                    )
                ],
            )
        )
        if len(chosen) >= 3:
            break
    return chosen


async def compose(req, stage, run, evidence, trace, query, memory, start, sufficient):
    material = {
        i: [v["filename"], v.get("origin", v["kind"]), safe_data(v["text"])]
        for i, v in evidence.items()
    }
    claims = []
    if evidence and run.left < 2:
        raise Reject(
            "Model budget exhausted before verification. Narrow your question."
        )
    if evidence and not trace.get("generation_error"):
        stage("Preparing answer citations")
        try:
            answer = await run.ask(
                "Writer",
                "Answer as ordered self-contained Markdown claims. For each give E identifiers and exact contiguous quotes from their texts. No inline citations, links or page references. Explain calculations, disagreements and uncertainty. Label generated visual observations as tentative. Omit unsupported claims.",
                Answer,
                [query, material],
            )
            valid = []
            for c in answer.claims:
                c.text = guard(c.text)
                for support in c.sources:
                    if support.id in evidence:
                        support.quote = (
                            quote_in_source(support.quote, evidence[support.id]["text"])
                            or ""
                        )

                if re.search(r"\[E?\d+\]|\b(?:page|pp?\.)\s*\d+", c.text, re.I):
                    continue
                if any(
                    not one(
                        "select id from elements where id=?", evidence[s.id]["element"]
                    )
                    for s in c.sources
                    if s.id in evidence
                ):
                    raise Reject("Source was deleted. Retry with the current library.")
                if all(
                    s.id in evidence
                    and s.quote.strip()
                    and s.quote in evidence[s.id]["text"]
                    and guard(s.quote)
                    for s in c.sources
                ):
                    valid.append(c)
            if valid:
                stage("Checking claims against original passages")
                check = await run.ask(
                    "Verifier",
                    "List only zero-based indices of claims fully supported by their own quotes. Reject invented numbers, attribution, quotations and unsupported interpretations.",
                    Check,
                    [[i, c.model_dump()] for i, c in enumerate(valid)],
                )
                for i, c in enumerate(valid):
                    if i in check.supported:
                        claims.append(
                            dict(
                                text=c.text,
                                kind=c.kind,
                                sources=[
                                    dict(
                                        **s.model_dump(),
                                        **{
                                            k: v
                                            for k, v in evidence[s.id].items()
                                            if k != "text"
                                        },
                                    )
                                    for s in c.sources
                                ],
                            )
                        )
        except Reject as exc:
            if not str(exc).startswith(
                ("OpenRouter ", "Free OpenRouter", "Daily free OpenRouter", "OpenCode ")
            ) or "safety" in str(exc):
                raise
            trace["generation_error"] = "Free provider unavailable"
    if (
        evidence
        and not claims
        and (trace.get("generation_error") or sufficient or trace.get("reused_from"))
    ):
        claims = source_excerpts(query, evidence)
        if claims:
            trace["response_mode"] = "excerpts"
    trace.update(
        calls=run.calls,
        visited=trace.get("visited_count", trace.get("visited", 0)),
        evidence={i: v["node"] for i, v in evidence.items()},
        seconds=round(time.monotonic() - start, 2),
    )
    log(
        "retrieval",
        request=req.id,
        chat=req.chat,
        visited=trace.get("visited_count", trace.get("visited", 0)),
        calls=run.calls,
        evidence=len(evidence),
        seconds=trace["seconds"],
    )
    text = "\n\n".join(
        c["text"] + " " + " ".join("[" + s["id"] + "]" for s in c["sources"])
        for c in claims
    )
    if len(claims) > 1 and not trace.get("response_mode"):
        text = "\n".join("- " + line for line in text.split("\n\n"))
    if trace.get("response_mode") == "excerpts":
        text = (
            "The provider was unavailable. Here are the closest source passages. Retry from sources to generate an answer.\n\n"
            if trace.get("generation_error")
            else "The sources support these passages. I could not confirm a broader answer.\n\n"
        ) + text
    if not claims:
        text = "The selected passages did not establish an answer. Try a more specific question or another document."
    elif (
        not trace.get("generation_error")
        and not sufficient
        and not trace.get("reused_from")
    ):
        text += "\n\nThe available evidence only partially answers this question."
    return text, claims, trace, safe_data(memory)[:1800]
