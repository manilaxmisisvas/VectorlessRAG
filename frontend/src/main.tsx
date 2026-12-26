import { Button } from "./button";
import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, useNavigate, useLocation } from "react-router-dom";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { create } from "zustand";
import { motion } from "framer-motion";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import highlight from "rehype-highlight";
import "highlight.js/styles/github-dark.css";
import { api, Inspector, visitorReady } from "./Inspect";
import {
  Library,
  Search,
  PanelLeft,
  SquarePen,
  Moon,
  Sun,
  Settings2,
  Network,
  Plus,
  ArrowUp,
  Square,
  Copy,
  ThumbsUp,
  ThumbsDown,
  RotateCw,
  GitBranch,
  Quote,
  Trash2,
  Upload,
  FileText,
  X,
  Download,
  ScanText,
  ArrowUpRight,
  Pin,
  PinOff,
  BookOpen,
  Columns2,
} from "lucide-react";
import TreeExplorer from "./TreeExplorer";
import "./style.css";

const cloud = import.meta.env.MODE === "cloud";
const client = new QueryClient();
const useTheme = create<{ dark: boolean; flip: () => void }>((set) => ({
  dark: localStorage.theme === "dark",
  flip: () =>
    set((s) => {
      localStorage.theme = s.dark ? "light" : "dark";
      return { dark: !s.dark };
    }),
}));
function Logo() {
  return (
    <span className="logo">
      <img src="/nodes.svg" alt="" />
    </span>
  );
}
function IndexProgress({ doc }: { doc: any }) {
  const p = doc.progress;
  if (!p) return null;
  const eta =
    p.seconds === 1
      ? "Taking longer than estimated"
      : p.seconds
        ? p.seconds < 60
          ? "About a minute or less"
          : "About " + Math.ceil(p.seconds / 60) + " min left"
        : "Estimating time...";
  return (
    <div className="index-progress" role="status">
      <progress aria-label="Document indexing" value={p.percent} max={100} />
      <small>
        {p.percent}% &middot; {eta}
      </small>
    </div>
  );
}
function App() {
  const { dark, flip } = useTheme(),
    go = useNavigate(),
    route = useLocation().pathname;
  const [side, sidebar] = useState(innerWidth > 850),
    [view, set] = useState<any>(),
    [q, search] = useState(""),
    [filter, filterBy] = useState(""),
    [text, type] = useState(""),
    [scope, choose] = useState<string[]>([]),
    [menu, pop] = useState(false),
    [pending, queue] = useState<File[]>([]),
    [notice, tell] = useState(""),
    [busy, status] = useState(""),
    [draft, show] = useState(""),
    [reply, display] = useState(""),
    [upload, progress] = useState("");
  const input = useRef<HTMLInputElement>(null),
    bottom = useRef<HTMLDivElement>(null),
    cancel = useRef<AbortController>(null);
  const [treeId, selectTree] = useState("");
  const cid = route.split("/chat/")[1],
    lib = route === "/library" || route === "/trees";
  function useApi(path: string, interval?: number) {
    return useQuery<any>({
      queryKey: [path],
      queryFn: () => api(path),
      refetchInterval: interval || false,
      retry: 1,
    });
  }
  const docs = useApi("documents", 2500),
    health = useApi("system/status", 10000),
    chats = useApi("conversations?q=" + encodeURIComponent(q)),
    messages = useApi("conversations/" + (cid || "new") + "/messages");
  const list: any[] = docs.data || [],
    turns: any[] = cid ? messages.data || [] : [];
  useEffect(() => {
    bottom.current?.scrollIntoView();
  }, [turns.length, draft, reply, cid]);
  useEffect(() => {
    if (notice) {
      const id = setTimeout(() => tell(""), 6500);
      return () => clearTimeout(id);
    }
  }, [notice]);
  function nav(path: string) {
    if (busy) {
      tell("Stop the current request before switching conversations.");
      return;
    }
    go(path);
    set(null);
    choose([]);
    pop(false);
    type("");
    if (innerWidth <= 850) sidebar(false);
  }
  function report(e: any) {
    tell(e.message || "Request failed");
  }
  async function action(fn: () => Promise<any>) {
    try {
      await fn();
      client.invalidateQueries();
    } catch (e) {
      report(e);
    }
  }
  const watched =
    view?.data?.preview || view?.waiting
      ? list.find((d) => d.id === view.data.document_id)
      : null;
  useEffect(() => {
    if (
      !watched?.version &&
      !(view?.waiting && watched && JSON.parse(watched.stats).elements)
    )
      return;
    let live = true;
    api("documents/" + watched.id + "/tree")
      .then((data) => {
        if (live)
          set((v: any) =>
            v?.data?.document_id === watched.id
              ? { title: "Knowledge tree", data }
              : v,
          );
      })
      .catch(report);
    return () => {
      live = false;
    };
  }, [watched?.id, watched?.version, watched?.stats, view?.waiting]);
  async function openNode(id: string, tree?: any) {
    if (tree?.preview) {
      function find(n: any): any {
        return n.node_id === id ? n : n.children.map(find).find(Boolean);
      }
      const { children, ...node } = find(tree);
      set({ title: "Knowledge tree", data: tree, node });
      return;
    }
    try {
      const base = "trees/" + id.split(".")[0];
      set({
        title: "Knowledge tree",
        data: tree || (await api(base)),
        node: await api(base + "/nodes/" + id),
      });
    } catch (e) {
      report(e);
    }
  }
  async function preview(id: string, offset = 0) {
    set({
      title: "Extracted content",
      data: await api("documents/" + id + "/content?offset=" + offset),
      more: () => action(() => preview(id, offset + 30)),
    });
  }
  async function send(retry?: any) {
    const question = retry?.question || text.trim();
    if (!question || busy || upload) return;
    if (pending.length) {
      tell("Upload your attachments first.");
      return;
    }
    const ctrl = new AbortController();
    cancel.current = ctrl;
    status("Starting…");
    show(question);
    display("");
    type("");
    pop(false);
    let id = cid;
    try {
      if (!id) {
        id = (await api("conversations", "POST")).id;
        go("/chat/" + id);
      }
      const payload = JSON.stringify({
        id: crypto.randomUUID(),
        chat: id,
        question,
        scope,
        retry: retry?.id,
      });
      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: payload,
        signal: ctrl.signal,
      });
      if (!res.ok) throw Error("Check the question and document selection.");
      const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "",
        done = false;
      while (true) {
        const part = await reader.read();
        if (part.done) break;
        buf += part.value;
        const events = buf.split("\n\n");
        buf = events.pop()!;
        for (const s of events) {
          const event = JSON.parse(s.slice(6));
          if (event.error) throw Error(event.error);
          if (event.stage) status(event.stage);
          if (event.delta) display((x) => x + event.delta);
          if (event.done) done = true;
        }
      }
      if (
        !done &&
        !(await api("conversations/" + id + "/messages")).some(
          (t: any) => t.id === JSON.parse(payload).id,
        )
      )
        throw Error("Stream interrupted. Checking history…");
    } catch (e: any) {
      if (e.name !== "AbortError") report(e);
      if (!retry) type(question);
    } finally {
      await client.invalidateQueries();
      status("");
      show("");
      display("");
    }
  }
  async function uploadFiles() {
    const ids: string[] = [];
    for (const f of pending) {
      try {
        await visitorReady;
        if (cloud && f.size > 4 * 1024 * 1024)
          throw Error("Choose a file under 4 MiB for this Vercel workspace.");
        const fd = new FormData();
        fd.append("file", f);
        progress(f.name + " · 0%");
        const result: any = await new Promise((resolve, reject) => {
          const xhr = new XMLHttpRequest();
          xhr.open("POST", "/api/documents/upload");
          xhr.responseType = "json";
          xhr.upload.onprogress = (e) =>
            progress(
              f.name + " · " + Math.round((100 * e.loaded) / e.total) + "%",
            );
          xhr.onload = () =>
            xhr.status === 200
              ? resolve(xhr.response)
              : reject(Error(xhr.response?.detail || "Upload failed"));
          xhr.onerror = () => reject(Error("Network error"));
          xhr.send(fd);
        });
        ids.push(result.id);
      } catch (e) {
        report(e);
      }
    }
    queue([]);
    progress("");
    if (!lib) choose([...new Set([...scope, ...ids])]);
    docs.refetch();
  }
  const attach = () => input.current?.click();
  const files = (
    <div className="chips">
      {pending.map((f, i) => (
        <Button
          key={i}
          onClick={() => queue(pending.filter((_, j) => i !== j))}
        >
          {f.name}
          <X />
        </Button>
      ))}
      {pending.length > 0 && (
        <Button className="primary" disabled={!!upload} onClick={uploadFiles}>
          {upload || "Upload " + pending.length}
        </Button>
      )}
    </div>
  );
  const composer = (
    <div className="composer">
      {files}
      <textarea
        value={text}
        rows={2}
        maxLength={4000}
        placeholder="Ask a question about your documents…"
        onChange={(e) => type(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            send();
          }
        }}
      />
      <div className="row">
        <Button title="Attach files" onClick={attach}>
          <Plus />
        </Button>
        <Button onClick={() => pop(!menu)}>
          <Library />
          {scope.length ? scope.length + " selected" : "All documents"}
        </Button>
        <span className="grow" />
        <Button
          className="primary send"
          aria-label={busy ? "Stop" : "Send"}
          disabled={!busy && !text.trim()}
          onClick={() => (busy ? cancel.current?.abort() : send())}
        >
          {busy ? <Square /> : <ArrowUp />}
        </Button>
      </div>
      {menu && (
        <div className="popup">
          <Button onClick={() => choose([])}>All documents</Button>
          {list.map((d) => (
            <label key={d.id}>
              <input
                type="checkbox"
                checked={scope.includes(d.id)}
                onChange={() =>
                  choose(
                    scope.includes(d.id)
                      ? scope.filter((i) => i !== d.id)
                      : [...scope, d.id],
                  )
                }
              />
              {d.name} · {d.status}
            </label>
          ))}
        </div>
      )}
      {list
        .filter((d) => scope.includes(d.id))
        .map((d) => (
          <Button
            key={d.id}
            onClick={() => choose(scope.filter((i) => i !== d.id))}
          >
            {d.name} · {d.status}
            <X />
          </Button>
        ))}
    </div>
  );
  return (
    <div
      className={"app " + (dark ? "dark" : "")}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        queue([...pending, ...Array.from(e.dataTransfer.files)]);
      }}
    >
      <input
        hidden
        multiple
        type="file"
        ref={input}
        onChange={(e) => {
          queue([...pending, ...Array.from(e.target.files || [])]);
          e.target.value = "";
        }}
      />
      {side && (
        <nav>
          <div className="row brand">
            <Logo />
            <strong className="grow">VLRAG</strong>
            <Button title="Collapse sidebar" onClick={() => sidebar(false)}>
              <PanelLeft />
            </Button>
          </div>
          <Button className="primary" onClick={() => nav("/")}>
            <SquarePen />
            New chat
          </Button>
          <Button
            className={route === "/library" ? "selected" : ""}
            onClick={() => nav("/library")}
          >
            <Library />
            Document library<span className="ml-auto">{list.length}</span>
          </Button>
          <Button
            className={route === "/trees" ? "selected" : ""}
            onClick={() => nav("/trees")}
          >
            <Network />
            Knowledge trees
          </Button>
          <label className="search">
            <Search />
            <input
              placeholder="Search chats"
              value={q}
              onChange={(e) => search(e.target.value)}
            />
          </label>

          <div className="grow overflow-auto">
            {[true, false].map((pinned) => {
              const group = (chats.data || []).filter(
                (c: any) => Boolean(c.pinned) === pinned,
              );
              return group.length ? (
                <div className="chat-group" key={String(pinned)}>
                  <small>{pinned ? "PINNED" : "RECENT CHATS"}</small>
                  {group.map((c: any) => (
                    <div
                      className={"row " + (cid === c.id ? "selected" : "")}
                      key={c.id}
                    >
                      <Button
                        className="grow min-w-0"
                        onClick={() => nav("/chat/" + c.id)}
                      >
                        <span className="truncate">{c.title}</span>
                      </Button>
                      <Button
                        title={c.pinned ? "Unpin chat" : "Pin chat"}
                        aria-label={c.pinned ? "Unpin chat" : "Pin chat"}
                        aria-pressed={!!c.pinned}
                        onClick={() =>
                          action(() =>
                            api(
                              "conversations/" +
                                c.id +
                                "/pin?pinned=" +
                                !c.pinned,
                              "PATCH",
                            ),
                          )
                        }
                      >
                        {c.pinned ? <PinOff /> : <Pin />}
                      </Button>
                      <Button
                        title="Delete chat"
                        onClick={() =>
                          confirm("Delete conversation?") &&
                          action(async () => {
                            await api("conversations/" + c.id, "DELETE");
                            if (cid === c.id) nav("/");
                          })
                        }
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  ))}
                </div>
              ) : null;
            })}
            {!chats.data?.length && <p>No conversations yet</p>}
          </div>
          <Button onClick={flip}>
            {dark ? <Sun /> : <Moon />}
            {dark ? "Light" : "Dark"} mode
          </Button>
          <Button
            onClick={() =>
              set({
                title: "System status",
                data: health.data || { backend: "Offline" },
              })
            }
          >
            <Settings2 />
            System status
          </Button>
          <div className="foot">
            <i className={health.data?.storage ? "online" : ""} />
            {cloud ? "Vercel Drive" : "Local storage"} · SQLite
          </div>
        </nav>
      )}
      <main>
        <header className="row">
          {!side && (
            <Button onClick={() => sidebar(true)}>
              <PanelLeft />
            </Button>
          )}
          <b className="grow">
            {lib
              ? route === "/trees"
                ? "Knowledge trees"
                : "Document library"
              : cid
                ? "Conversation"
                : "New chat"}
          </b>
          <Button
            onClick={() =>
              set({
                title: "System status",
                data: health.data || { backend: "Offline" },
              })
            }
          >
            <i
              className={
                health.data?.gemini ||
                health.data?.openrouter_configured ||
                health.data?.opencode_configured
                  ? "online"
                  : ""
              }
            />
            {health.isError
              ? "Backend offline"
              : health.data?.provider === "OpenCode"
                ? "OpenCode / Free"
                : health.data?.provider === "OpenRouter"
                  ? "OpenRouter / Free"
                  : health.data?.gemini
                    ? health.data.model
                    : "Configure API keys"}
          </Button>
        </header>
        {route === "/trees" ? (
          <TreeExplorer
            docs={list}
            id={treeId}
            select={selectTree}
            library={() => nav("/library")}
          />
        ) : lib ? (
          <article>
            <h1>Your documents</h1>
            <p className="page-intro">
              Upload files, check indexing progress and manage originals.
              {cloud && " Maximum file size is 4 MiB."}
            </p>
            <div className="row">
              <input
                className="grow min-w-0"
                placeholder="Filter by name or status"
                onChange={(e) => filterBy(e.target.value)}
                value={filter}
              />
              <Button className="primary" onClick={attach}>
                <Upload />
                Upload
              </Button>
            </div>
            {files}
            {!list.length && (
              <p>Drop files here or select Upload to get started.</p>
            )}
            {list
              .filter((d) =>
                (d.name + d.status)
                  .toLowerCase()
                  .includes(filter.toLowerCase()),
              )
              .map((d) => (
                <section key={d.id}>
                  <div className="row">
                    <FileText />
                    <b className="grow">{d.name}</b>
                    <small className="job-stage">{d.status}</small>
                  </div>
                  <IndexProgress doc={d} />
                  <p>
                    {Math.ceil(d.size / 1024)} KB ·{" "}
                    {new Date(d.created * 1000).toLocaleDateString()} · v
                    {d.version}{" "}
                    {Object.entries(JSON.parse(d.stats))
                      .filter(([k, v]) => v)
                      .map(([k, v]) => " · " + v + " " + k)}
                  </p>
                  <div className="chips">
                    <Button
                      title="Open in Knowledge Trees"
                      onClick={() => {
                        selectTree(d.id);
                        nav("/trees");
                      }}
                    >
                      <Network />
                      {d.version ? "Tree" : "Tree preview"}
                    </Button>
                    <Button
                      disabled={!d.version && !JSON.parse(d.stats).elements}
                      onClick={() => action(() => preview(d.id))}
                    >
                      <ScanText />
                      Content
                    </Button>
                    <a
                      href={"/api/documents/" + d.id + "/original"}
                      title="Download original"
                    >
                      <Download />
                    </a>
                    <Button
                      title={
                        d.status.startsWith("Failed")
                          ? "Resume indexing"
                          : "Reprocess"
                      }
                      disabled={
                        d.status !== "Ready" && !d.status.startsWith("Failed")
                      }
                      onClick={() =>
                        action(() =>
                          api("documents/" + d.id + "/reprocess", "POST"),
                        )
                      }
                    >
                      <RotateCw />
                      {d.status.startsWith("Failed") ? "Resume" : ""}
                    </Button>
                    <Button
                      title="Delete"
                      onClick={() =>
                        confirm(
                          "Delete all versions? Saved answers and backups may retain excerpts.",
                        ) && action(() => api("documents/" + d.id, "DELETE"))
                      }
                    >
                      <Trash2 />
                    </Button>
                  </div>
                </section>
              ))}
          </article>
        ) : (
          <>
            {!turns.length && !busy ? (
              <motion.article
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                className="welcome"
              >
                <Logo />
                <h1>What would you like to explore?</h1>
                <p>
                  Ask across your documents. Follow the tree to each source.
                </p>
                {composer}
                <div className="cards">
                  {[
                    [
                      Upload,
                      "Upload documents",
                      "PDF, Office, images, code & more",
                    ],
                    [BookOpen, "Summarize", "What are the key findings?"],
                    [
                      Columns2,
                      "Compare sources",
                      "Where do the documents disagree?",
                    ],
                  ].map(([Icon, label, val]: any, i) => (
                    <Button
                      key={label}
                      onClick={() => (i ? type(val) : attach())}
                    >
                      <Icon />
                      <b>{label}</b>
                      <span>{val}</span>
                    </Button>
                  ))}
                </div>
              </motion.article>
            ) : (
              <>
                <article>
                  {turns.map((t) => (
                    <div key={t.id}>
                      <div className="user">{t.question}</div>
                      <div className="row">
                        <Logo />
                        <b>VLRAG {t.retry ? "· Revised" : ""}</b>
                      </div>
                      <div className="answer">
                        <Markdown
                          skipHtml
                          remarkPlugins={[gfm]}
                          rehypePlugins={[highlight]}
                          disallowedElements={["img", "a"]}
                        >
                          {t.answer}
                        </Markdown>
                      </div>
                      <div className="chips">
                        <Button
                          title="Copy"
                          onClick={() =>
                            navigator.clipboard
                              .writeText(t.answer)
                              .then(() => tell("Copied"))
                          }
                        >
                          <Copy />
                        </Button>
                        {[1, -1].map((v) => (
                          <Button
                            key={v}
                            disabled={!!busy}
                            className={t.feedback === v ? "selected" : ""}
                            title={
                              v === 1
                                ? "Like"
                                : "Dislike and explore alternatives"
                            }
                            onClick={() =>
                              action(async () => {
                                await api(
                                  "messages/" + t.id + "/feedback?value=" + v,
                                  "POST",
                                );
                                if (v < 0) await send(t);
                                else tell("Feedback saved");
                              })
                            }
                          >
                            {v === 1 ? <ThumbsUp /> : <ThumbsDown />}
                          </Button>
                        ))}
                        <Button
                          title="Retry"
                          disabled={!!busy}
                          onClick={() => send(t)}
                        >
                          <RotateCw />
                          {t.feedback !== -1 &&
                          (t.trace?.generation_error ||
                            t.trace?.response_mode === "excerpts")
                            ? "Retry from sources"
                            : ""}
                        </Button>
                        <Button
                          onClick={() =>
                            set({ title: "Citations", data: t.claims })
                          }
                        >
                          <Quote />
                          Sources
                        </Button>
                        <Button
                          onClick={() =>
                            set({ title: "Retrieval trace", data: t.trace })
                          }
                        >
                          <GitBranch />
                          Trace
                        </Button>
                      </div>
                    </div>
                  ))}
                  {busy && (
                    <>
                      <div className="user">{draft}</div>
                      <p aria-live="polite" className="animate-pulse">
                        {busy}
                      </p>
                      {busy.startsWith("Question queued") && (
                        <div className="queued">
                          <small>
                            Keep this tab open. Answering starts automatically
                            when indexing finishes.
                          </small>
                          {list
                            .filter(
                              (d) =>
                                !d.version &&
                                (!scope.length || scope.includes(d.id)) &&
                                d.progress,
                            )
                            .map((d) => (
                              <div key={d.id}>
                                <b>{d.name}</b>
                                <IndexProgress doc={d} />
                              </div>
                            ))}
                        </div>
                      )}
                      <pre>{reply}</pre>
                    </>
                  )}
                  <div ref={bottom} />
                </article>
                <footer>{composer}</footer>
              </>
            )}
          </>
        )}
      </main>
      {view &&
        (view.waiting ? (
          <aside className="inspector">
            <div className="row">
              <h2 className="grow">Knowledge tree</h2>
              <Button aria-label="Close inspector" onClick={() => set(null)}>
                <X />
              </Button>
            </div>
            <section>
              <b>{watched?.name}</b>
              <p>{watched?.status || "Document unavailable"}</p>
              {watched && <IndexProgress doc={watched} />}
              {watched && !watched.status.startsWith("Failed") && (
                <p>
                  The source outline will appear here after extraction. You can
                  queue your question now.
                </p>
              )}
            </section>
          </aside>
        ) : (
          <Inspector
            key={view.title}
            view={view}
            set={set}
            openNode={openNode}
          />
        ))}
      {notice && (
        <div role="alert" onClick={() => tell("")}>
          {notice}
        </div>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <HashRouter>
      <App />
    </HashRouter>
  </QueryClientProvider>,
);
