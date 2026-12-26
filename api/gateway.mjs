import { createHash, randomBytes } from "node:crypto";
import { readFile, readdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { Sandbox } from "@vercel/sandbox";

const token = process.env.VLRAG_GATEWAY_TOKEN?.trim();
const json = (status, detail, headers = {}) =>
  Response.json(
    { detail },
    { status, headers: { "cache-control": "no-store", ...headers } },
  );

function visitorSession(request) {
  const cookie = request.headers
    .get("cookie")
    ?.match(/(?:^|; *)__Host-vlrag-guest=([a-f0-9]{64})(?:;|$)/);
  const id = cookie?.[1] ?? randomBytes(32).toString("hex");
  return {
    visitor: createHash("sha256").update(id).digest("hex"),
    headers: cookie
      ? {}
      : {
          "set-cookie":
            "__Host-vlrag-guest=" +
            id +
            "; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000",
        },
  };
}

async function start() {
  const sandbox = await Sandbox.get({ name: "vlrag", resume: true });
  const url = sandbox.domain(8000);

  async function ready() {
    try {
      const response = await fetch(url + "/api/health", {
        headers: { "x-vlrag-token": token },
        redirect: "error",
        signal: AbortSignal.timeout(4000),
      });
      return response.ok && (await response.json()).backend === "Online";
    } catch {
      return false;
    }
  }
  if (await ready()) return url;

  // Install only the code shipped with this deployment. Keep the drive separate.
  const dir =
    "/vercel/app-" + (process.env.VERCEL_DEPLOYMENT_ID || "production");
  const files = (await readdir("backend", { recursive: true })).filter((path) =>
    /\.(py|sql|ini)$/.test(path),
  );
  await sandbox.writeFiles(
    await Promise.all(
      files.map(async (path) => ({
        path: dir + "/" + path,
        content: await readFile("backend/" + path),
      })),
    ),
  );
  const env = {
    VLRAG_GATEWAY_TOKEN: token,
    MAX_UPLOAD_SIZE_MB: "4",
    OPENROUTER_MODEL: "liquid/lfm-3-1.7b:free",
    OPENROUTER_VISION_MODEL:
      "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
  };
  for (const key of [
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENCODE_API_KEY",
  ]) {
    if (process.env[key]) env[key] = process.env[key].trim();
  }
  // Only one worker can migrate the database and own the background queue.
  await sandbox.runCommand({
    cmd: "flock",
    cwd: dir,
    env,
    detached: true,
    args: [
      "-n",
      "/tmp/vlrag.lock",
      "sh",
      "-ec",
      "test -d /mnt/workspace/data && mkdir -p /mnt/workspace/data/visitors && ln -sfn /mnt/workspace/data/visitors data && exec /vercel/venv/bin/python -m uvicorn cloud:app --host 0.0.0.0 --port 8000 --no-access-log",
    ],
  });
  for (let i = 0; i < 45; i++) {
    await sleep(1000);
    if (await ready()) return url;
  }
  throw new Error("Startup timeout");
}

let pending;
let validUntil = 0;
function backend() {
  if (!pending || Date.now() > validUntil) {
    validUntil = Date.now() + 60_000;
    pending = start();
  }
  return pending;
}

export default {
  async fetch(request) {
    if (!token) return json(503, "Workspace is not configured");
    const incoming = new URL(request.url);
    const origin = request.headers.get("origin");
    if (origin && origin !== incoming.origin)
      return json(403, "Invalid origin");
    const route =
      incoming.searchParams.get("route") ?? incoming.pathname.slice(5);
    incoming.searchParams.delete("route");
    const session = visitorSession(request);
    if (route === "session") return json(200, "Ready", session.headers);
    if (!/^[\w./-]+$/.test(route) || route.includes(".."))
      return json(400, "Invalid path");

    const headers = new Headers({
      "x-vlrag-token": token,
      "x-vlrag-visitor": session.visitor,
    });
    if (request.headers.has("content-type"))
      headers.set("content-type", request.headers.get("content-type"));
    try {
      const url = await backend();
      const result = await fetch(url + "/api/" + route + incoming.search, {
        method: request.method,
        headers,
        redirect: "manual",
        signal: request.signal,
        body: request.body,
        duplex: "half",
      });
      if (
        result.status >= 500 ||
        (result.status === 404 &&
          !result.headers.get("content-type")?.includes("json"))
      )
        validUntil = 0;
      const output = new Headers({
        "cache-control": "private, no-store",
        ...session.headers,
      });
      for (const key of ["content-type", "content-disposition"]) {
        if (result.headers.has(key)) output.set(key, result.headers.get(key));
      }
      return new Response(result.body, {
        status: result.status,
        headers: output,
      });
    } catch (error) {
      validUntil = 0;
      console.error(
        "Workspace unavailable",
        error.name,
        error.code,
        error.status,
        error.syscall,
      );
      return json(503, "Workspace is restarting. Please retry shortly.");
    }
  },
};
