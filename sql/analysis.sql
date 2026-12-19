-- Reports over collected spans. Each query is named; tracekit.analysis runs them by name.

-- name: trace_summary
-- One row per trace. duration_us is the longest span, which for a complete trace is the root.
SELECT trace_id,
       count(*)                                  AS spans,
       count(DISTINCT service)                   AS services,
       max(end_us - start_us)                    AS duration_us,
       bool_or(status = 'error')                 AS has_error,
       (SELECT count(*) FROM parentless p WHERE p.trace_id = s.trace_id) AS fragments,
       any_value(keep_reason)                    AS keep_reason
FROM spans s
GROUP BY trace_id
ORDER BY trace_id;

-- name: completeness
-- How many traces arrived whole (one root) and how many in pieces.
WITH t AS (SELECT trace_id, count(*) AS fragments FROM parentless GROUP BY trace_id)
SELECT count(*)                               AS traces,
       count(*) FILTER (WHERE fragments = 1)  AS whole,
       count(*) FILTER (WHERE fragments > 1)  AS in_pieces
FROM t;

-- name: service_graph
-- Who calls whom. gap is the caller's wait minus the callee's work: network, queueing, and whatever else
-- sits between the two programs. A large gap on one edge is a problem neither service's own timing shows.
SELECT caller, callee,
       count(*)                                                                         AS calls,
       count(*) FILTER (WHERE client_status = 'error')                                  AS failed,
       round(quantile_cont(client_end - client_start, 0.5) / 1000.0, 3)                 AS caller_wait_p50_ms,
       round(quantile_cont(server_end - server_start, 0.5) / 1000.0, 3)                 AS callee_work_p50_ms,
       round(quantile_cont((client_end - client_start) - (server_end - server_start), 0.5) / 1000.0, 3) AS gap_p50_ms
FROM calls
GROUP BY caller, callee
ORDER BY caller, callee;

-- name: self_time_by_service
SELECT service,
       count(*)                                         AS requests,
       round(quantile_cont(self_us, 0.5) / 1000.0, 3)   AS self_p50_ms,
       round(quantile_cont(self_us, 0.95) / 1000.0, 3)  AS self_p95_ms,
       round(quantile_cont(inclusive_us, 0.5) / 1000.0, 3) AS inclusive_p50_ms
FROM self_time
GROUP BY service
ORDER BY service;

-- name: error_origin
-- The service where an error started: its own request failed although every call it made succeeded.
SELECT service, count(*) AS errors_started_here
FROM self_time
WHERE status = 'error' AND failed_calls = 0
GROUP BY service
ORDER BY errors_started_here DESC, service;

-- name: error_spans_by_service
-- The naive count: how many error spans each service produced. Every service above the failing one
-- produces two (its failed call and its own failed request), the failing one produces one.
SELECT service, count(*) AS error_spans
FROM spans
WHERE status = 'error'
GROUP BY service
ORDER BY error_spans DESC, service;

-- name: causality_violations
-- Calls where the callee's span does not lie inside the caller's span. With synchronised clocks this
-- cannot happen; with skewed clocks it does.
SELECT count(*)                                                                           AS calls,
       count(*) FILTER (WHERE server_start < client_start OR server_end > client_end)     AS violations
FROM calls;
