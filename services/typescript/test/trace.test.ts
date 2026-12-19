import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { bucket, faultApplies, formatTraceparent, newSpanId, newTraceId, parseFault, parseTraceparent, sampled, spanJson } from "../src/trace.ts";

const T = "0af7651916cd43dd8448eb211c80319c";
const S = "b7ad6b7169203331";

test("shared vectors", () => {
  const lines = readFileSync(new URL("../../../spec/traceparent_vectors.txt", import.meta.url), "utf8").split("\n");
  let n = 0;
  for (const line of lines) {
    const fields = line.split(" ");
    if (fields.length < 2 || fields[0].startsWith("#")) continue;
    const header = fields[1] === "-" ? "" : Buffer.from(fields[1], "hex").toString("utf8");
    assert.equal(parseTraceparent(header) !== null, fields[0] === "ok", `${JSON.stringify(header)} should be ${fields[0]}`);
    n++;
  }
  assert.ok(n >= 40, `only ${n} vectors read`);
});

test("parse returns the fields and format inverts it", () => {
  const ctx = parseTraceparent(`  00-${T}-${S}-01\t`);
  assert.deepEqual(ctx, { traceId: T, spanId: S, flags: "01" });
  assert.equal(formatTraceparent(ctx!), `00-${T}-${S}-01`);
  assert.deepEqual(parseTraceparent(formatTraceparent(ctx!)), ctx);
});

test("sampled bit", () => {
  assert.deepEqual(["00", "01", "02", "03", "ff", "fe"].map(sampled), [false, true, false, true, true, false]);
});

test("generated ids are valid and distinct", () => {
  const seen = new Set<string>();
  for (let i = 0; i < 1000; i++) {
    const traceId = newTraceId();
    const spanId = newSpanId();
    assert.match(traceId, /^[0-9a-f]{32}$/);
    assert.match(spanId, /^[0-9a-f]{16}$/);
    assert.ok(!seen.has(traceId) && !seen.has(spanId));
    seen.add(traceId).add(spanId);
    assert.notEqual(parseTraceparent(formatTraceparent({ traceId, spanId, flags: "01" })), null);
  }
});

test("fault in baggage", () => {
  assert.deepEqual(parseFault("user=alice, fault=pricing:latency:20:40 ,other=1"), { service: "pricing", kind: "latency", percent: 20, millis: 40 });
  for (const bad of ["", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0", "fault=pricing:error:-1:0", "fault=pricing:error:x:0", "fault"]) {
    assert.equal(parseFault(bad), null, bad);
  }
});

test("bucket is the last eight hex characters modulo 100", () => {
  const id = "0af7651916cd43dd8448eb21000000c7";
  assert.equal(bucket(id), 99);
  assert.equal(bucket("0af7651916cd43dd8448eb2100000064"), 0);
  assert.equal(bucket("0af7651916cd43dd8448eb21ffffffff"), 4294967295 % 100);
  assert.ok(faultApplies({ service: "pricing", kind: "error", percent: 100, millis: 0 }, "pricing", id));
  assert.ok(!faultApplies({ service: "pricing", kind: "error", percent: 100, millis: 0 }, "orders", id));
  assert.ok(!faultApplies({ service: "pricing", kind: "error", percent: 99, millis: 0 }, "pricing", id));
});

test("span JSON parses back", () => {
  const line = spanJson({ traceId: T, spanId: S, parentId: "", service: "orders", kind: "client", peer: "pricing", startUs: 1700000000000001, endUs: 1700000000000900, status: "error" });
  assert.deepEqual(JSON.parse(line), { trace_id: T, span_id: S, parent_id: "", service: "orders", kind: "client", peer: "pricing", start_us: 1700000000000001, end_us: 1700000000000900, status: "error" });
});
