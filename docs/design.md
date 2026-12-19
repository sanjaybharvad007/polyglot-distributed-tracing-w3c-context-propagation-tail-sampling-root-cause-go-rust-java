# Design

## Why arguments and not a configuration file

Every node takes `key=value` arguments. A shared JSON topology file would have been tidier, and it would
have required a JSON reader in Java and Rust, which have none in their standard libraries. The nodes use
nothing outside their standard libraries, so that the comparison between languages is a comparison of the
languages and not of six dependency choices.

## The nodes

| Language | HTTP server | HTTP client | Random ids |
|---|---|---|---|
| Go | `net/http` | `net/http` | `crypto/rand` |
| Python | `http.server`, one thread per request | `http.client` | `secrets` |
| Java | `com.sun.net.httpserver` with a cached thread pool | `java.net.http` | `SecureRandom` |
| TypeScript | `node:http` | `node:http` | `node:crypto` |
| Rust | written here on `TcpListener`, one thread per connection | written here on `TcpStream` | `/dev/urandom` |
| Ruby | written here on `TCPServer`, one thread per connection | `net/http` | `SecureRandom` |

Rust and Ruby have no HTTP server in their standard libraries; theirs are short and
handle exactly what this system sends: a request line, headers, no body, `Connection: close`.

### Exporting after the reply

A node sends its spans to the collector only after it has answered its caller, so the caller never waits
for the collector. Go and Python hand the export to another thread; Node does it in the callback that
fires when the reply has been written; Java, Rust and Ruby do it on the handler thread after closing the
reply. A collector that is down costs a node nothing but a refused connection.

### Timestamps

Microseconds since 1970 from the wall clock. Node's `Date.now()` has millisecond resolution, so the
TypeScript node uses `performance.timeOrigin + performance.now()`.

Durations taken from two wall-clock readings can be wrong if the clock is adjusted in between. A
production tracer takes the start from the wall clock and the duration from a monotonic clock. That was
not done here.

## The collector

Spans arrive in whatever order the services finish. The collector groups them by trace id in memory and
treats a trace as finished when no span has arrived for `idle_ms`. Only then can it decide by what the
trace turned out to be:

1. any span failed: keep, reason `error`
2. the longest span is at least `slow_ms`: keep, reason `slow`
3. the first eight hex digits of the trace id, modulo 100, are below `keep_percent`: keep, reason `sampled`
4. otherwise drop

A span that arrives after its trace was decided follows the decision; the collector remembers the last
200,000 decisions for that. If more than `max_traces` traces are buffered, the one that has been quiet
longest is decided early.

The cost of deciding late is memory: every span of every trace in progress is held, including the ones
that will be dropped. The collector reports its high-water mark.

All of this is in `store.go`, which takes its clock and its output as arguments; the tests drive it with a
fake clock and a buffer.
