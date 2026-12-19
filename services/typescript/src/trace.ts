// Trace context, baggage faults and span encoding: the TypeScript implementation of spec/SPEC.md.
import { randomBytes } from "node:crypto";

export interface Context {
  traceId: string;
  spanId: string;
  flags: string;
}

const TRACEPARENT = /^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})(-.*)?$/s;

/** The context in a traceparent header value, or null if it is not valid. */
export function parseTraceparent(header: string): Context | null {
  // Not String.prototype.trim(): that also removes line separators, no-break spaces and the byte-order mark.
  const m = TRACEPARENT.exec(header.replace(/^[ \t]+|[ \t]+$/g, ""));
  if (!m) return null;
  const [, version, traceId, spanId, flags, rest] = m;
  if (version === "ff" || /^0+$/.test(traceId) || /^0+$/.test(spanId)) return null;
  if (version === "00" && rest !== undefined) return null;
  return { traceId, spanId, flags };
}

export function formatTraceparent(c: Context): string {
  return `00-${c.traceId}-${c.spanId}-${c.flags}`;
}

export function sampled(flags: string): boolean {
  return (parseInt(flags, 16) & 1) === 1;
}

function randomHex(bytes: number): string {
  for (;;) {
    const value = randomBytes(bytes).toString("hex");
    if (!/^0+$/.test(value)) return value;
  }
}

export const newTraceId = (): string => randomHex(16);
export const newSpanId = (): string => randomHex(8);

export interface Fault {
  service: string;
  kind: "latency" | "error";
  percent: number;
  millis: number;
}

/** The `fault` entry of a baggage header (fault=service:kind:percent:millis), or null. */
export function parseFault(baggage: string): Fault | null {
  for (const item of baggage.split(",")) {
    const trimmed = item.trim();
    const eq = trimmed.indexOf("=");
    if (eq < 0 || trimmed.slice(0, eq) !== "fault") continue;
    const parts = trimmed.slice(eq + 1).split(":");
    if (parts.length !== 4 || (parts[1] !== "latency" && parts[1] !== "error")) return null;
    if (!/^[0-9]+$/.test(parts[2]) || !/^[0-9]+$/.test(parts[3])) return null;
    const percent = Number(parts[2]);
    if (percent > 100) return null;
    return { service: parts[0], kind: parts[1], percent, millis: Number(parts[3]) };
  }
  return null;
}

/** 0..99 from the last eight hex characters of the trace id; the same in every language. */
export function bucket(traceId: string): number {
  return parseInt(traceId.slice(24, 32), 16) % 100;
}

export function faultApplies(f: Fault, service: string, traceId: string): boolean {
  return f.service === service && bucket(traceId) < f.percent;
}

export interface Span {
  traceId: string;
  spanId: string;
  parentId: string;
  service: string;
  kind: "server" | "client";
  peer: string;
  startUs: number;
  endUs: number;
  status: "ok" | "error";
}

export function spanJson(s: Span): string {
  return `{"trace_id":"${s.traceId}","span_id":"${s.spanId}","parent_id":"${s.parentId}","service":"${s.service}","kind":"${s.kind}","peer":"${s.peer}","start_us":${s.startUs},"end_us":${s.endUs},"status":"${s.status}"}`;
}
