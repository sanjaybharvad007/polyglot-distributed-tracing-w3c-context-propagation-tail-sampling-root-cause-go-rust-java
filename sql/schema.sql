-- One row per span, as written by the collector.
CREATE TABLE spans (
    trace_id    VARCHAR,
    span_id     VARCHAR,
    parent_id   VARCHAR,   -- empty when the span has no parent
    service     VARCHAR,
    kind        VARCHAR,   -- server: handling a request; client: waiting for another service
    peer        VARCHAR,   -- client spans: the service called
    start_us    BIGINT,    -- microseconds since 1970, by the clock of the service that made the span
    end_us      BIGINT,
    status      VARCHAR,   -- ok or error
    keep_reason VARCHAR    -- why the collector kept the trace: all, error, slow, sampled
);

-- A span whose parent is not in the data. A complete trace has exactly one: its root.
CREATE VIEW parentless AS
SELECT s.*
FROM spans s
LEFT JOIN spans p ON p.trace_id = s.trace_id AND p.span_id = s.parent_id
WHERE p.span_id IS NULL;

-- Each call seen from both sides: the caller's client span and the callee's server span.
CREATE VIEW calls AS
SELECT c.trace_id, c.service AS caller, s.service AS callee,
       c.span_id AS client_span, s.span_id AS server_span,
       c.start_us AS client_start, c.end_us AS client_end, s.start_us AS server_start, s.end_us AS server_end,
       c.status AS client_status, s.status AS server_status
FROM spans c
JOIN spans s ON s.trace_id = c.trace_id AND s.parent_id = c.span_id AND s.kind = 'server'
WHERE c.kind = 'client';

-- Time a service spent on a request itself: its server span minus the time it waited for the services it called.
CREATE VIEW self_time AS
SELECT s.trace_id, s.service, s.span_id, s.status,
       s.end_us - s.start_us AS inclusive_us,
       s.end_us - s.start_us - coalesce(sum(c.end_us - c.start_us), 0) AS self_us,
       count(c.span_id) FILTER (WHERE c.status = 'error') AS failed_calls
FROM spans s
LEFT JOIN spans c ON c.trace_id = s.trace_id AND c.parent_id = s.span_id AND c.kind = 'client'
WHERE s.kind = 'server'
GROUP BY s.trace_id, s.service, s.span_id, s.status, s.start_us, s.end_us;
