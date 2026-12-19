# Specification

Six programs in six languages implement this document. They share no code. What keeps them compatible is
this text, the vectors in `traceparent_vectors.txt`, and the differential test that runs all six on the
same generated input.

## 1. Trace context

A request carries its trace in the `traceparent` header, as defined by the W3C Trace Context
recommendation:

```text
00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01
│  │                                │                └ flags, 2 hex digits; bit 0 = sampled
│  │                                └ id of the caller's span, 16 hex digits
│  └ trace id, 32 hex digits
└ version
```

### Parsing

1. Remove spaces (0x20) and horizontal tabs (0x09) from both ends. Remove nothing else.
2. The result must be at least 55 bytes long.
3. Bytes 0-1 are the version, bytes 3-34 the trace id, bytes 36-51 the span id, bytes 53-54 the flags.
   Bytes 2, 35 and 52 must be `-`.
4. Version, trace id, span id and flags consist only of `0`-`9` and `a`-`f`. Upper case is invalid.
5. Version `ff` is invalid. A trace id or span id of all zeros is invalid.
6. If the version is `00`, the length must be exactly 55.
7. For any other version, either the length is 55 or byte 55 is `-`; whatever follows is ignored.

Step 1 is where independent implementations drift apart: every language has a convenient "trim" function
and no two of them remove the same set of characters. See finding 1 in the README.

### What a service does with it

- A valid header: the service's server span gets the header's trace id and, as parent, the header's span id.
- No header, or an invalid one: the service starts a new trace with flags `01`. Its server span has no parent.
- For each call it makes, the service creates a client span and sends
  `00-<trace id>-<client span id>-<flags>`. Flags are passed on unchanged.

## 2. Baggage

The `baggage` header is forwarded unchanged on every outgoing call. One entry is interpreted:

```text
fault=<service>:<kind>:<percent>:<millis>
```

`kind` is `latency` or `error`; `percent` is 0-100; `millis` is a non-negative integer. The fault applies
in the named service to the traces for which

```text
int(last 8 hex digits of the trace id, base 16) mod 100  <  percent
```

Because the choice is a function of the trace id, every language computes the same answer, and the load
generator knows which requests were affected without being told.

- `latency`: the service works `millis` longer.
- `error`: the service makes no calls and answers 500.

## 3. Service behaviour

`GET /work`:

1. Read the trace context and baggage. Start the server span.
2. Sleep `work_ms` (plus the fault's time, if it applies).
3. Unless an error fault applies, call each downstream service in order: start a client span, `GET /work`
   with `traceparent` and `baggage`, end the span. A reply other than 200, or no reply, makes the client
   span an error. Later calls are still made.
4. The server span is an error if the fault says so or if any call failed.
5. Answer 200 `ok` or 500 `error`.
6. After the answer has been sent, post the request's spans to the collector, if the trace is sampled.

`GET /health` answers 200.

## 4. Spans

One JSON object per line, posted to the collector's `/v1/spans`:

| Field | |
|---|---|
| `trace_id` | 32 hex digits |
| `span_id` | 16 hex digits |
| `parent_id` | 16 hex digits, or empty |
| `service` | name of the service that made the span |
| `kind` | `server` (handling a request) or `client` (waiting for another service) |
| `peer` | client spans: the service called |
| `start_us`, `end_us` | microseconds since 1970 |
| `status` | `ok` or `error` |

Service names contain only `a`-`z`, `0`-`9` and `-`, so no value ever needs escaping.

## 5. Sampling

Three decisions exist, and they use three different parts of the trace id so that none of them is
correlated with another:

| Decision | Made by | Uses |
|---|---|---|
| Which traces a fault applies to | every service | last 8 hex digits |
| Head sampling (the sampled flag) | the client that starts the trace | hex digits 8-15 |
| Tail sampling of healthy traces | the collector | first 8 hex digits |

A service exports a trace's spans if the sampled bit of the flags is set (`sampling=propagate`, the
default). With `sampling=independent:P` each service instead decides for itself, from its own random span
id, with probability P percent. That mode exists to measure what it breaks.

## 6. Command line

Every node accepts the same arguments:

```text
<node> parse
<node> serve name=NAME port=PORT [work_ms=N] [calls=peer:port,peer:port] [collector=PORT]
             [offset_ms=N] [sampling=propagate:100|independent:P] [tracing=0|1]
```

`parse` reads header values from standard input, one per line, and prints `ok <trace id> <span id>
<flags>` or `invalid` for each. `offset_ms` is added to every timestamp the node reports, to imitate a
wrong clock. `tracing=0` neither sends `traceparent` nor exports spans.

Two nodes have one extra switch each, to bring back a defect that the traces exposed:
`split_reply=1` (Python) and `nodelay=0` (Java). See finding 3 in the README.
