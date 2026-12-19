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
