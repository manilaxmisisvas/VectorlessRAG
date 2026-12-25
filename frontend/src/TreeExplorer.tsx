import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Network, ChevronRight, FileText, Braces, Library } from "lucide-react";
import { JSONTree } from "react-json-tree";
import { api } from "./Inspect";

function Branch({ n, depth, search, selected, pick, expanded }: any) {
  const [open, toggle] = useState(depth < 1);
  const match = (x: any): boolean =>
    [x.title, x.summary, x.node_id].join(" ").toLowerCase().includes(search) ||
    x.children.some(match);
  if (!match(n)) return null;
  const visible = search || open || expanded;
  return (
    <div className="twig">
      <div
        className={"row " + (selected.node_id === n.node_id ? "selected" : "")}
      >
        {n.children.length ? (
          <button
            aria-label={visible ? "Collapse branch" : "Expand branch"}
            aria-expanded={Boolean(visible)}
            onClick={() => toggle(!open)}
          >
            <ChevronRight
              style={{ transform: visible ? "rotate(90deg)" : "" }}
            />
          </button>
        ) : (
          <FileText />
        )}
        <button
          className="grow min-w-0"
          title={n.title}
          onClick={() => {
            pick(n);
            toggle(true);
          }}
        >
          <span className="truncate">{n.title}</span>
          {n.page_start && <small>p. {n.page_start}</small>}
        </button>
      </div>
      {visible &&
        n.children.map((child: any) => (
          <Branch
            key={child.node_id}
            n={child}
            depth={depth + 1}
            {...{ search, selected, pick, expanded }}
          />
        ))}
    </div>
  );
}

function Explore({ root }: any) {
  const [selected, pick] = useState(root),
    [search, find] = useState(""),
    [raw, toggle] = useState(false),
    [expanded, expand] = useState(false);
  const source = useQuery({
    queryKey: ["node", selected.node_id],
    enabled: !!selected.content_reference,
    queryFn: () =>
      api(
        "trees/" +
          selected.source_references.tree +
          "/nodes/" +
          selected.node_id,
      ),
  });
  const original = selected.original || source.data?.original;
  return (
    <>
      {root.preview && (
        <p className="outline-note">
          Source preview. The complete tree will open here once indexing
          finishes.
        </p>
      )}
      <div className="chips tree-tools">
        <input
          className="grow min-w-0"
          placeholder="Search titles, summaries or node IDs"
          value={search}
          onChange={(e) => find(e.target.value)}
        />
        <button
          onClick={() => {
            find("");
            expand(!expanded);
          }}
        >
          {expanded ? "Collapse all" : "Expand all"}
        </button>
        <button onClick={() => toggle(!raw)}>
          <Braces />
          {raw ? "Explore" : "JSON"}
        </button>
      </div>
      {raw ? (
        <div className="raw-tree">
          <JSONTree data={root} />
        </div>
      ) : (
        <div className="tree-layout">
          <div className="branches">
            <Branch
              key={String(expanded)}
              n={root}
              depth={0}
              search={search.trim().toLowerCase()}
              {...{ selected, pick, expanded }}
            />
          </div>
          <div className="tree-detail">
            <small>
              {selected.node_type.toUpperCase()}{" "}
              {selected.page_start &&
                " / PAGE " +
                  selected.page_start +
                  (selected.page_end > selected.page_start
                    ? "-" + selected.page_end
                    : "")}
            </small>
            <h2>{selected.title}</h2>
            <p>{selected.summary}</p>
            {selected.metadata?.summary_method && (
              <small>{selected.metadata.summary_method}</small>
            )}
            {selected.entities?.length > 0 && (
              <p>
                <b>Entities</b>
                <br />
                {selected.entities.join(", ")}
              </p>
            )}
            {selected.children.length > 0 && (
              <section>
                <small>CHILD NODES</small>
                {selected.children.map((n: any) => (
                  <button key={n.node_id} onClick={() => pick(n)}>
                    <ChevronRight />
                    {n.title}
                  </button>
                ))}
              </section>
            )}
            {source.isFetching && <p>Loading original...</p>}
            {source.isError && (
              <p>Original unavailable. Check the document version.</p>
            )}
            {original && (
              <>
                <h2>Original content</h2>
                <pre>{original.text}</pre>
              </>
            )}
            <details>
              <summary>Node metadata</summary>
              <JSONTree data={{ ...selected, children: undefined }} />
            </details>
          </div>
        </div>
      )}
    </>
  );
}

export default function TreeExplorer({ docs, id, select, library }: any) {
  const d =
    docs.find((x: any) => x.id === id) ||
    docs.find((x: any) => x.version) ||
    docs[0];
  const stats = JSON.parse(d?.stats || "{}");
  const ready = !!(d?.version || stats.elements);
  const tree = useQuery({
    queryKey: ["tree", d?.id, d?.version, ready],
    enabled: ready,
    queryFn: () => api("documents/" + d.id + "/tree"),
  });
  return (
    <article className="tree-page">
      <h1>Knowledge trees</h1>
      <p className="page-intro">
        Follow branches from the document summary to the original passages.
      </p>
      {!d ? (
        <button onClick={library}>
          <Library />
          Open document library
        </button>
      ) : (
        <>
          <div className="row doc-picker">
            <Network />
            <select
              aria-label="Select document"
              value={d.id}
              onChange={(e) => select(e.target.value)}
            >
              {docs.map((x: any) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </select>
            <small>
              {d.version
                ? "v" + d.version + " / " + stats.nodes + " nodes"
                : "Preview"}
            </small>
          </div>
          {!ready ? (
            <p>{d.status}</p>
          ) : tree.isError ? (
            <button onClick={() => tree.refetch()}>Retry loading tree</button>
          ) : tree.data ? (
            <Explore key={tree.data.node_id + d.id} root={tree.data} />
          ) : (
            <p>Loading hierarchy...</p>
          )}
        </>
      )}
    </article>
  );
}
