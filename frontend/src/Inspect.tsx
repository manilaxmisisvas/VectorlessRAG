import React, { useState } from "react";
import { JSONTree } from "react-json-tree";
import { ChevronRight, FileText, GitBranch, Quote, X } from "lucide-react";
// Let the first parallel library requests share one anonymous browser cookie.
export const visitorReady = import.meta.env.MODE === "cloud"
  ? fetch("/api/session", { cache: "no-store" }).catch(() => undefined)
  : Promise.resolve();
export async function api(path: string, method = "GET", body?: any) {
  await visitorReady;
  const r = await fetch("/api/" + path, { method, body });
  const data = await r.json();
  if (!r.ok)
    throw Error(
      typeof data.detail === "string" ? data.detail : "Invalid request",
    );
  return data;
}
function Branch({ n, pick, search, selected }: any) {
  const match = (v: any): boolean =>
    [v.title, v.summary, v.node_id].join(" ").toLowerCase().includes(search) ||
    v.children.some(match);
  if (!match(n)) return null;
  return (
    <details
      open={
        !!search ||
        n.level === 0 ||
        selected?.startsWith(n.node_id + ".") ||
        undefined
      }
    >
      <summary>
        <button
          className={selected === n.node_id ? "selected" : ""}
          onClick={(event) => {
            pick(n.node_id);
            if (!n.children.length) event.preventDefault();
          }}
        >
          {n.title} <small>{n.node_type}</small>
        </button>
      </summary>
      {n.children.map((k: any) => (
        <Branch
          key={k.node_id}
          n={k}
          pick={pick}
          search={search}
          selected={selected}
        />
      ))}
    </details>
  );
}
export function Inspector({ view, set, openNode }: any) {
  const [search, find] = useState("");
  const [raw, toggle] = useState(false);
  const { title, data, node } = view;
  return (
    <aside
      className="inspector"
      ref={(el) => {
        if (el && node && el.dataset.selected !== node.node_id) {
          el.dataset.selected = node.node_id;
          el.scrollTop = 0;
        }
      }}
    >
      <div className="row">
        <h2 className="grow">{title}</h2>
        <button onClick={() => toggle(!raw)}>{raw ? "Explore" : "JSON"}</button>
        <button aria-label="Close inspector" onClick={() => set(null)}>
          <X />
        </button>
      </div>
      {raw ? (
        <JSONTree data={data} shouldExpandNodeInitially={(_, v, l) => l < 2} />
      ) : title === "Knowledge tree" ? (
        <>
          {data.preview && (
            <div className="outline-note">
              <b>Source outline</b>
              <p>
                Browse the extracted content here. This preview switches to the
                Gemini knowledge tree when indexing succeeds.
              </p>
            </div>
          )}
          <input
            placeholder="Find a node…"
            value={search}
            onChange={(e) => find(e.target.value.toLowerCase())}
          />
          {node && (
            <section>
              <b>{node.title}</b>
              <p>{node.summary}</p>
              <small>
                {node.node_id} {node.page_start && " · p. " + node.page_start}
              </small>
              <pre>{node.original?.text}</pre>
              <JSONTree data={node} />
            </section>
          )}
          <Branch
            n={data}
            pick={(id: string) => openNode(id, data)}
            search={search}
            selected={node?.node_id}
          />
        </>
      ) : title === "Citations" ? (
        data.length ? (
          data.map((c: any, i: number) => (
            <section key={i}>
              <small>{c.kind} · source matched</small>
              <p>{c.text}</p>
              {c.sources.map((s: any, j: number) => (
                <div key={j}>
                  <button onClick={() => openNode(s.node)}>
                    <Quote />
                    {s.id} · {s.filename} {s.page && "p. " + s.page} {s.table}{" "}
                    {s.sheet} {s.lines?.join("–")}
                    <ChevronRight />
                  </button>
                  <blockquote>{s.quote}</blockquote>
                </div>
              ))}
            </section>
          ))
        ) : (
          "No supported claims."
        )
      ) : title === "Retrieval trace" ? (
        <>
          <p>
            {data.visited} nodes · {data.calls} calls · {data.seconds}s
          </p>
          {data.steps.map((s: any, i: number) => (
            <section key={i}>
              <b>Step {i + 1}</b>
              {s.candidates.map((n: any) => (
                <button
                  className={n.selected ? "selected" : ""}
                  key={n.id}
                  onClick={() => openNode(n.id)}
                >
                  <GitBranch />
                  {n.title}
                </button>
              ))}
              {s.evaluation && (
                <p>
                  {s.evaluation.sufficient
                    ? "Evidence sufficient"
                    : s.evaluation.missing}{" "}
                  {s.evaluation.contradictions}
                </p>
              )}
            </section>
          ))}
        </>
      ) : title === "Extracted content" ? (
        <>
          {data.map((e: any) => (
            <section key={e.index}>
              <small>
                {e.kind} {e.page && " · p. " + e.page}
              </small>
              <pre>{e.text}</pre>
            </section>
          ))}
          {data.length === 30 && (
            <button onClick={view.more}>Next elements</button>
          )}
        </>
      ) : (
        Object.entries(data).map(([k, v]) => (
          <section key={k}>
            <b>{k}</b>
            <p>{Array.isArray(v) ? v.join(", ") : String(v)}</p>
          </section>
        ))
      )}
    </aside>
  );
}
