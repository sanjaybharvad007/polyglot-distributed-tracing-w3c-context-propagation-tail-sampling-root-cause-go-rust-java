"""Load collected spans into DuckDB and answer questions about them."""
import pathlib
import re

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]


def queries() -> dict:
    text = (ROOT / "sql" / "analysis.sql").read_text()
    parts = re.split(r"^-- name: (\w+)\s*$", text, flags=re.M)
    return {name: body.strip() for name, body in zip(parts[1::2], parts[2::2])}


def connect(spans) -> duckdb.DuckDBPyConnection:
    """`spans` is a path to the collector's NDJSON file or a list of span dictionaries."""
    con = duckdb.connect()
    con.execute((ROOT / "sql" / "schema.sql").read_text())
    if isinstance(spans, (str, pathlib.Path)):
        if pathlib.Path(spans).stat().st_size:
            con.execute("""INSERT INTO spans SELECT trace_id, span_id, parent_id, service, kind, peer, start_us, end_us, status, keep_reason
                           FROM read_json(?, format='newline_delimited', columns={trace_id:'VARCHAR', span_id:'VARCHAR', parent_id:'VARCHAR', service:'VARCHAR',
                           kind:'VARCHAR', peer:'VARCHAR', start_us:'BIGINT', end_us:'BIGINT', status:'VARCHAR', keep_reason:'VARCHAR'})""", [str(spans)])
    else:
        rows = [(s["trace_id"], s["span_id"], s.get("parent_id", ""), s["service"], s["kind"], s.get("peer", ""), s["start_us"], s["end_us"], s["status"], s.get("keep_reason", "all")) for s in spans]
        if rows:
            con.executemany("INSERT INTO spans VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return con


def run(con, name: str) -> list:
    cur = con.execute(queries()[name])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def blame_latency(con, slow_share: float = 0.1) -> dict:
    """Which service makes the slow traces slow?

    The slowest `slow_share` of traces are compared with the rest. For each service two numbers are computed:
    how much longer its requests took in the slow traces (inclusive time, which is what a dashboard of
    per-service latency shows), and how much more of its own time it spent (self time). Each gives a ranking.
    """
    rows = con.execute("""
        WITH d AS (SELECT trace_id, max(inclusive_us) AS duration_us FROM self_time GROUP BY trace_id),
             cut AS (SELECT quantile_cont(duration_us, ?) AS threshold FROM d),
             labelled AS (SELECT st.*, d.duration_us >= cut.threshold AS slow FROM self_time st JOIN d USING (trace_id), cut)
        SELECT service,
               avg(inclusive_us) FILTER (WHERE slow) - avg(inclusive_us) FILTER (WHERE NOT slow) AS inclusive_excess_us,
               avg(self_us) FILTER (WHERE slow) - avg(self_us) FILTER (WHERE NOT slow)           AS self_excess_us
        FROM labelled GROUP BY service""", [1 - slow_share]).fetchall()
    by_inclusive = sorted(rows, key=lambda r: (-(r[1] or 0), r[0]))
    by_self = sorted(rows, key=lambda r: (-(r[2] or 0), r[0]))
    return {"by_inclusive_time": [r[0] for r in by_inclusive], "by_self_time": [r[0] for r in by_self],
            "inclusive_excess_ms": {r[0]: (r[1] or 0) / 1000 for r in rows}, "self_excess_ms": {r[0]: (r[2] or 0) / 1000 for r in rows}}


def blame_errors(con) -> dict:
    """Which service causes the errors? By counting error spans, and by finding where errors start."""
    return {"by_error_spans": [r["service"] for r in run(con, "error_spans_by_service")],
            "by_origin": [r["service"] for r in run(con, "error_origin")]}


def waterfall(spans: list, width: int = 60) -> str:
    """A text drawing of one trace: each span as a bar on a shared time axis, children indented under parents."""
    if not spans:
        return ""
    by_parent, ids = {}, {s["span_id"] for s in spans}
    for s in spans:
        by_parent.setdefault(s["parent_id"] if s["parent_id"] in ids else "", []).append(s)
    t0 = min(s["start_us"] for s in spans)
    total = max(max(s["end_us"] for s in spans) - t0, 1)
    lines = []

    def draw(span, depth):
        a = int((span["start_us"] - t0) / total * width)
        b = max(a + 1, int((span["end_us"] - t0) / total * width))
        label = span["service"] if span["kind"] == "server" else f"{span['service']} -> {span['peer']}"
        mark = "!" if span["status"] == "error" else ""
        lines.append(f"{'  ' * depth + label + mark:<34.34s} {' ' * a}{'#' * (b - a)}{' ' * (width - b)} {(span['end_us'] - span['start_us']) / 1000:8.2f} ms")
        for child in sorted(by_parent.get(span["span_id"], []), key=lambda s: s["start_us"]):
            draw(child, depth + 1)

    for root in sorted(by_parent.get("", []), key=lambda s: s["start_us"]):
        draw(root, 0)
    return "\n".join(lines)
