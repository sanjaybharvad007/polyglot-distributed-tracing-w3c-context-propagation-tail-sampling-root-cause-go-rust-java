// The TypeScript service node.
//
//   node src/node.ts parse
//   node src/node.ts serve name=pricing port=9004 work_ms=1 calls=ledger:9006 collector=9000
import http from "node:http";
import { faultApplies, formatTraceparent, newSpanId, newTraceId, parseFault, parseTraceparent, sampled, spanJson } from "./trace.ts";
import type { Span } from "./trace.ts";

interface Config {
  name: string;
  port: number;
  workMs: number;
  calls: [string, number][];
  collector: number;
  offsetUs: number;
  mode: string;
  percent: number;
  tracing: boolean;
}

function parseArgs(args: string[]): Config {
  const c: Config = { name: "", port: 0, workMs: 0, calls: [], collector: 0, offsetUs: 0, mode: "propagate", percent: 100, tracing: true };
  for (const arg of args) {
    const eq = arg.indexOf("=");
    const key = arg.slice(0, eq);
    const value = arg.slice(eq + 1);
    if (key === "name") c.name = value;
    else if (key === "port") c.port = Number(value);
    else if (key === "work_ms") c.workMs = Number(value);
    else if (key === "collector") c.collector = Number(value);
    else if (key === "offset_ms") c.offsetUs = Number(value) * 1000;
    else if (key === "tracing") c.tracing = value !== "0";
    else if (key === "sampling") {
      const [mode, percent] = value.split(":");
      c.mode = mode;
      c.percent = Number(percent ?? 100);
    } else if (key === "calls") {
      c.calls = value.split(",").filter((item) => item.includes(":")).map((item) => [item.split(":")[0], Number(item.split(":")[1])]);
    }
  }
  return c;
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function get(port: number, headers: Record<string, string>): Promise<number> {
  return new Promise((resolve) => {
    const req = http.request({ host: "127.0.0.1", port, path: "/work", method: "GET", headers, agent: false, timeout: 10_000 }, (res) => {
      res.resume();
      res.on("end", () => resolve(res.statusCode ?? 0));
    });
    req.on("error", () => resolve(0));
    req.on("timeout", () => req.destroy());
    req.end();
  });
}

function exportSpans(collector: number, spans: Span[]): void {
  const body = spans.map((s) => spanJson(s) + "\n").join("");
  const req = http.request({ host: "127.0.0.1", port: collector, path: "/v1/spans", method: "POST", agent: false, timeout: 2000,
    headers: { "Content-Type": "application/x-ndjson", "Content-Length": Buffer.byteLength(body) } }, (res) => res.resume());
  req.on("error", () => {});
  req.end(body);
}

function serve(c: Config): void {
  // Date.now() has millisecond resolution; performance.timeOrigin + performance.now() gives microseconds.
  const now = () => Math.round((performance.timeOrigin + performance.now()) * 1000) + c.offsetUs;
  const server = http.createServer(async (req, res) => {
    if (req.url === "/health") return void res.end("ok");
    if (req.url !== "/work") return void res.writeHead(404).end("not found");
    const header = (name: string) => (Array.isArray(req.headers[name]) ? (req.headers[name] as string[])[0] : ((req.headers[name] as string | undefined) ?? ""));
    const parent = parseTraceparent(header("traceparent"));
    const traceId = parent ? parent.traceId : newTraceId();
    const parentId = parent ? parent.spanId : "";
    const flags = parent ? parent.flags : "01";
    const baggage = header("baggage");
    const serverId = newSpanId();
    const start = now();
    let keep = sampled(flags);
    if (c.mode === "independent") keep = parseInt(serverId.slice(0, 8), 16) % 100 < c.percent;
    const fault = parseFault(baggage);
    const hit = fault !== null && faultApplies(fault, c.name, traceId);
    await sleep(c.workMs + (hit && fault!.kind === "latency" ? fault!.millis : 0));
    let status: "ok" | "error" = "ok";
    const spans: Span[] = [];
    if (hit && fault!.kind === "error") {
      status = "error";
    } else {
      for (const [peer, port] of c.calls) {
        const clientId = newSpanId();
        const clientStart = now();
        const headers: Record<string, string> = {};
        if (c.tracing) headers.traceparent = formatTraceparent({ traceId, spanId: clientId, flags });
        if (baggage) headers.baggage = baggage;
        const code = await get(port, headers);
        const clientStatus = code === 200 ? "ok" : "error";
        if (clientStatus === "error") status = "error";
        spans.push({ traceId, spanId: clientId, parentId: serverId, service: c.name, kind: "client", peer, startUs: clientStart, endUs: now(), status: clientStatus });
      }
    }
    spans.push({ traceId, spanId: serverId, parentId, service: c.name, kind: "server", peer: "", startUs: start, endUs: now(), status });
    res.writeHead(status === "ok" ? 200 : 500).end(status, () => {
      if (c.tracing && keep && c.collector) exportSpans(c.collector, spans);
    });
  });
  server.listen(c.port, "127.0.0.1");
}

async function parseLoop(): Promise<void> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(chunk as Buffer);
  const lines = Buffer.concat(chunks).toString("utf8").split("\n");
  lines.pop();
  const out = lines.map((line) => {
    const ctx = parseTraceparent(line);
    return ctx ? `ok ${ctx.traceId} ${ctx.spanId} ${ctx.flags}` : "invalid";
  });
  process.stdout.write(out.map((l) => l + "\n").join(""));
}

const [command, ...rest] = process.argv.slice(2);
if (command === "parse") await parseLoop();
else if (command === "serve") serve(parseArgs(rest));
else {
  console.error("usage: node.ts parse | node.ts serve name=... port=... [...]");
  process.exit(2);
}
