# Polyglot distributed tracing: W3C context propagation, tail sampling and root-cause analysis across six languages

One request passes through six services written in six languages: Go, Python, Java, TypeScript, Rust and
Ruby. Each service implements the same written specification on its own standard library, with no shared
code and no tracing library. A collector in Go gathers their spans and decides which traces to keep. SQL
on DuckDB turns the spans into answers: who calls whom, where time goes, which service broke.

The project asks what it takes for tracing to work across languages, and measures it:

- Do six independent implementations of one header format agree? (Their first versions did not.)
- Does the context survive every hop under load?
- Which sampling strategy keeps the traces worth keeping?
- Can the traces name a faulty service without being told which one it is?
- Can they correct for clocks that disagree?

Everything in this file was measured on one machine with 2 CPU cores. The services do no real work; each
sleeps for a millisecond. The numbers describe the tracing machinery and should not be read as benchmarks
of the languages.

## Results in one table

| Question | Measured answer |
|---|---|
| Did six parsers written from one specification agree? | First versions: no, on 730 of 20,000 generated headers, in five different ways. After correction: yes, on 100,000 of 100,000 |
| Does context survive six languages under load? | 3,000 of 3,000 traces arrived whole, with all 11 spans correctly linked |
| What does tracing add to a hop? | 0.13 ms (Rust) to 0.82 ms (Java) per request through two nodes, at the median |
| What did the traces find in the system itself? | Two services were adding 42 ms and 44 ms to every call by sending a reply in two pieces. Neither showed in its own timing |
| Head sampling at 10% | Stores 9.7% of spans and keeps 10% of the failed traces |
| Each service sampling 10% on its own | Stores 10.8% of spans and not one whole trace out of 2,000 |
| Tail sampling | Stores 11.7% of spans and keeps every failed trace (77 of 77) and every slow one (108 of 108) |
| Which service is slow? | Ranking by request time names the right one for 2 of 6 faults; ranking by own time, 6 of 6 |
| Which service is failing? | Counting error spans names the right one for 1 of 6 faults; finding where errors start, 6 of 6 |
| Clocks wrong by up to 320 ms | Recovered from the traces to within 0.17 ms; calls that looked impossible: 2,000 of 2,000 before, 0 after |
| Collector throughput | About 300,000 spans per second received, with a Python sender (a lower bound) |

## Contents

1. [Technologies](#technologies)
2. [Quick start](#quick-start)
3. [The system](#the-system)
4. [Findings](#findings)
5. [What did not work](#what-did-not-work)
6. [Limitations](#limitations)
7. [What was not run](#what-was-not-run)
8. [Reproducing the numbers](#reproducing-the-numbers)
9. [Layout](#layout)
10. [Testing](#testing)
11. [References](#references)

## Technologies

| Technology | Used for | Run here? |
|---|---|---|
| Go | Service node, trace library, collector with tail sampling | Yes, 16 tests, also under the race detector |
| Python | Service node, process harness, load generator, fuzzer, analysis | Yes, 57 tests |
| Java 21 | Service node on the JDK's HTTP server and client | Yes, 8 tests |
| TypeScript on Node 22 | Service node on `node:http` | Yes, 7 tests; not type-checked (see limitations) |
| Rust | Service node with an HTTP server and client written on `std::net` | Yes, 8 tests |
| Ruby 3.3 | Service node on `TCPServer` and `net/http` | Yes, 8 tests |
| SQL on DuckDB | Views and reports over the spans | Yes |
| W3C Trace Context | The `traceparent` header | Implemented six times; not run against the W3C's own test suite |
| W3C Baggage | Carrying a fault instruction through every hop | One entry interpreted; the rest forwarded |
| Differential fuzzing | Finding where the six parsers disagree | Yes |
| Tail sampling | Keeping traces by how they ended | Yes |
| HTTP/1.1 by hand | The Rust and Ruby servers, the Rust client | Yes |
| NDJSON | Span transport and storage | Yes |
| `go test`, `cargo test`, `node --test`, minitest, pytest | Test runners | Yes |
| Make and Bash | Build and demo | Yes |
| matplotlib | Figures | Yes |
| Docker Compose | One container per service | **Written, not run** |
| GitHub Actions | CI workflow | **Written, not run** |

## Quick start

Needs Go 1.22+, a Rust toolchain, a JDK 17+, Node 22.18+, Ruby 3.0+ and Python 3.10+.

```bash
pip install -r requirements.txt
make build              # Go node and collector, Rust node, Java node -> build/
make test               # every suite in every language
bash scripts/demo.sh    # start everything, inject a fault, let the traces find it
```

The demo slows down one service for 15% of requests and prints the slowest request as the six programs
recorded it:

```text
gateway                            ############################################################    60.30 ms
  gateway -> orders                 ###########################################################    59.17 ms
    orders                          ##########################################################     58.34 ms
      orders -> inventory            ###########                                                   10.80 ms
        inventory                     #########                                                     8.43 ms
          inventory -> notify            ######                                                     5.90 ms
            notify                         #                                                        1.76 ms
      orders -> pricing                         ##############################################     46.41 ms
        pricing                                  ############################################      44.52 ms
          pricing -> ledger                        ##########################################      41.96 ms
            ledger                                  #########################################      41.09 ms

Which service makes the slow requests slow?
  ranked by request time: orders, gateway, ledger, pricing, inventory, notify
  ranked by own time:     ledger, pricing, orders, inventory, notify, gateway
```

Running one node by hand:

```bash
build/tracenode-rust serve name=ledger port=9006 work_ms=1 collector=9000
echo '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01' | ruby services/ruby/node.rb parse
```

## The system

```text
                                   ┌─► inventory (Java) ──────► notify (Ruby)
 client ─► gateway (Go) ─► orders (Python)
                                   └─► pricing (TypeScript) ──► ledger (Rust)

 every service ── spans, after replying ──► collector (Go) ──► spans.ndjson ──► DuckDB ──► sql/
```

A request produces 11 spans: one server span in each of the six services and one client span for each of
the five calls. The trace id travels in the `traceparent` header. A fault instruction can travel beside it
in the `baggage` header, which is how the experiments make one chosen service slow or failing without
restarting anything.

[spec/SPEC.md](spec/SPEC.md) is the document the six nodes implement.
[docs/design.md](docs/design.md) explains the collector and the analysis.

## Findings

### 1. Six parsers written from one specification disagreed on 3.7% of generated headers

Each language's node was written from the specification, with the parser done the way that language makes
natural: the built-in trim function, then a pattern or a few comparisons. Then all six were run on the
same 20,000 generated headers (valid ones with zero to three mutations).

![Headers accepted by the first version of each parser](results/figures/conformance_first_versions.png)

They disagreed on 730 headers. 4,054 of the 20,000 are valid; every first version accepted more than that.
The cause was the same in all six and different in each: the specification says to remove spaces and tabs
from the ends, and no language's trim function removes exactly that.

| Language | First version used | Which also removes |
|---|---|---|
| Go | `strings.TrimSpace` | all Unicode white space, such as U+2003 and U+0085 |
| Rust | `str::trim` | the same; Go and Rust behaved identically |
| Python | `str.strip()` | Unicode white space and the separators U+001C to U+001F |
| Java | `String.trim()` | every character up to U+0020, including NUL, and no Unicode spaces |
| TypeScript | `String.prototype.trim()` | Unicode white space and the byte-order mark U+FEFF, which nothing else removes |
| Ruby | `String#strip` | NUL and ASCII white space, and no Unicode spaces |

A second cause appeared only in Java and TypeScript: in a regular expression `.` does not match a line
terminator, so a future-version header whose ignored tail contained U+2028 or a carriage return was
rejected by those two and accepted by the rest.

After replacing each trim with an explicit "spaces and tabs" and letting `.` match everything, the six
agree on 100,000 of 100,000 headers (98,177 distinct), each accepting the same 20,284. Agreement is not
proof of correctness. All six also pass 54 vectors whose expected results were written by hand from the
specification.

Why it matters: when one service accepts a header and the next rejects it, the second starts a new trace,
and one request becomes two unrelated traces. Nothing fails, and nothing reports it.

### 2. Context survives all six languages under load

3,000 requests from 4 concurrent clients.

| | |
|---|---|
| Requests answered 200 | 3,000 of 3,000 |
| Traces with all 11 spans | 3,000 of 3,000 |
| Traces arriving in more than one piece | 0 |
| Calls where the callee's span lies outside the caller's | 0 of 15,500 |
| Spans rejected by the collector as malformed | 0 |

The last-but-one row includes the 100 warm-up requests. The system test also checks the exact shape of
the tree: each of the 11 spans has the parent the topology says it should have.

### 3. The traces found two defects in the system that produced them

The service-graph report joins each call's two sides: how long the caller waited and how long the callee
worked. The difference is the gap. When the whole system first ran, one edge stood out (the table is from
the experiment that reproduces it).

| Call | Caller waits | Callee works | Gap |
|---|---|---|---|
| gateway → orders | 50.52 ms | 8.80 ms | **42.23 ms** |
| orders → inventory | 4.21 ms | 3.37 ms | 0.80 ms |
| orders → pricing | 3.31 ms | 2.68 ms | 0.62 ms |
| inventory → notify | 2.26 ms | 1.09 ms | 1.17 ms |
| pricing → ledger | 1.51 ms | 1.08 ms | 0.42 ms |

Medians over 500 calls. The Python `orders` service reported 8.8 ms for a request that its caller waited
50.5 ms for. Its own timing was honest: the 42 ms passed after it had finished. Python's `http.server`
writes the response headers and the body as two small writes; the second waits for the first to be
acknowledged, and the caller's operating system delays that acknowledgement. Sending the reply in one
write brought the gap to 0.28 ms and the whole request from 52.0 ms to 10.2 ms.

The same defect was then found in the Java node by the hop-cost experiment (next finding): two Java nodes
talking to each other took 44.0 ms per request with nothing to do. The JDK's built-in HTTP server also
writes headers and body separately. Setting `sun.net.httpserver.nodelay` brought it to 2.8 ms. In the
default system the Java service is called by Python and showed no stall; I did not investigate why that
caller is not affected.

Both original behaviours are kept behind a switch (`split_reply=1`, `nodelay=0`) so the measurement can be
repeated.

### 4. What a traced hop costs in each language

Two nodes of the same language, no work, one client, 900 requests after warm-up.

![Request time through two nodes, tracing off and on](results/figures/hop_cost.png)

| Language | Tracing off | Tracing on | Added |
|---|---|---|---|
| Rust | 0.36 ms | 0.49 ms | 0.13 ms |
| Go | 0.31 ms | 0.60 ms | 0.29 ms |
| TypeScript | 3.12 ms | 3.52 ms | 0.39 ms |
| Python | 1.02 ms | 1.48 ms | 0.46 ms |
| Ruby | 0.81 ms | 1.44 ms | 0.63 ms |
| Java | 1.96 ms | 2.77 ms | 0.82 ms |

Medians. "Added" covers creating three spans, sending one header, and competing for two cores with the
export that happens after the reply. These are six small programs, so the column "tracing off" says more about how each was written than about its language; the Rust
and Ruby servers, for instance, open a new connection for every call. The TypeScript figure is dominated
by a timer: Node's `setTimeout(0)` still waits about a millisecond per node.

### 5. Sampling: the cheap strategies lose exactly the traces that matter

The same 2,000 requests were sent four times. 77 of them fail (a fault in `notify`) and 108 are slow (a
40 ms fault in `pricing`).

![Four sampling strategies](results/figures/sampling.png)

| Strategy | Spans stored | Whole traces | Failed traces kept whole | Slow traces kept whole |
|---|---|---|---|---|
| Keep everything | 22,000 (100%) | 2,000 | 77 of 77 | 108 of 108 |
| Head sampling 10%, decided once and passed on | 2,134 (9.7%) | 194 | 8 of 77 | 11 of 108 |
| 10% decided by each service on its own | 2,380 (10.8%) | **0** | 0 of 77 | 0 of 108 |
| Tail sampling: errors, slow, 3% of the rest | 2,574 (11.7%) | 234 | 77 of 77 | 108 of 108 |

- **Head sampling** decides before anything is known about the request, so it keeps failures at the same
  rate as everything else: one in ten.
- **Independent sampling** is what happens when each team configures "10%" in its own service. It costs
  slightly more than head sampling and yields fragments of 999 different traces and no complete one. The
  chance that six independent 10% decisions all say yes is one in a million.
- **Tail sampling** costs about the same as head sampling and keeps every failed and every slow trace.

What tail sampling costs is memory in the collector and a delay before anything is written. It must hold
every span of every unfinished trace, including those it will drop: at most 674 spans here against 143
for head sampling, and 113,971 spans (10,361 traces) in the throughput test below. It also needs all
spans of a trace to reach the same collector, which this single collector gets for free.

### 6. A service's request time blames its callers; its own time does not

A fault was put into each service in turn. The analysis saw only the spans.

![Rank of the faulty service under each method](results/figures/rootcause.png)

| Fault in | Slow: rank by request time | Slow: rank by own time | Failing: rank by error spans | Failing: rank by where errors start |
|---|---|---|---|---|
| gateway | 1 | 1 | 1 | 1 |
| orders | 2 | 1 | 2 | 1 |
| inventory | 2 | 1 | 3 | 1 |
| pricing | 1 | 1 | 3 | 1 |
| notify | 4 | 1 | 4 | 1 |
| ledger | 4 | 1 | 4 | 1 |
| **Named correctly** | **2 of 6** | **6 of 6** | **1 of 6** | **6 of 6** |

A service's request time includes the time it waits for the services below it. When `ledger` is 40 ms
slow, `pricing`, `orders` and `gateway` are each 40 ms slow too, and a per-service latency chart shows
four services degrading together with nothing to tell them apart. Subtracting the time spent waiting
leaves only `ledger`.

Errors behave the same way, more sharply. Each service above the failing one records two error spans (its
failed call and its own failed request) while the failing one records one, so counting error spans ranks
the cause last among the services involved. The cause is the service whose request failed although none
of its own calls did.

The faults here are simple: one service, a fixed 40 ms or a plain failure. Two simultaneous faults, or a
slow service that makes its callers time out, would be harder and were not tried.

### 7. Clock offsets of hundreds of milliseconds are recovered to a fraction of a millisecond

Each service's clock was set wrong by a random amount between -250 and +250 ms.

| Service | True offset from gateway | Estimated | Error |
|---|---|---|---|
| orders | 320 ms | 320.037 ms | 0.037 ms |
| inventory | -88 ms | -87.991 ms | 0.009 ms |
| pricing | 37 ms | 37.107 ms | 0.107 ms |
| notify | 168 ms | 168.114 ms | 0.114 ms |
| ledger | -141 ms | -140.832 ms | 0.168 ms |

Before correction, the callee's span lay outside the caller's span in 2,000 of 2,000 calls: replies
arriving before their requests. After correction, in none.

The method assumes a request and its reply take equally long on the wire. The errors above are that
assumption failing slightly, and they do not come from the offsets: a control run with every clock right
gave "offsets" of up to 0.173 ms in the same pattern. On one machine the asymmetry is a fraction of a
millisecond. Across a real network it would be larger, and the method's error with it.

### 8. The collector takes in about 300,000 spans per second

440,000 spans in batches of 1,100, sent by two Python threads.

| Mode | Spans per second | Written to disk | Most spans held in memory |
|---|---|---|---|
| Keep everything | 300,000 | 100% (97 MB) | 105,809 |
| Tail sampling, 5% of healthy traces | 338,000 | 6.8% (6.7 MB) | 113,971 |

The sender is part of the measurement, so these are lower bounds. One run each.

## What did not work

- **The first version of every parser.** Finding 1. Six out of six is the result, and the reason this
  project has a differential test at all.
- **Two-write replies in Python and Java.** Finding 3. Both are how the respective standard library's
  examples look.
- **The first sampling experiment was wrong and looked fine.** Head sampling kept 77 of 77 failed traces,
  as good as tail sampling. The fault and the sampling decision were both derived from the last eight
  digits of the trace id, so "sampled" and "faulty" were the same traces. The three decisions now use
  three different parts of the id (see the specification, section 5), and the real figure is 8 of 77. The
  tail sampler had the mirror-image problem: its 3% of healthy traces were all faulty ones, so it kept
  none of the healthy.
- **Ranking by request time**, which is what I would have looked at first. Finding 6.
- **A shared JSON topology file.** Dropped for `key=value` arguments, because Java and Rust would each
  have needed a JSON reader written for it.
- **A test's arithmetic, twice.** The collector test expected 9 sampled traces where two of the ten
  buckets were already kept for other reasons; the code was right.

## Limitations

- **The services do nothing.** They sleep. Costs that depend on real work, payload sizes or connection
  pools do not appear.
- **One machine, two cores, no network.** Every latency includes contention between the processes being
  measured and the one measuring them.
- **Calls are sequential.** A service calls its downstream services one after another. Parallel calls
  would make own time harder to define (waiting for two calls at once) and are not handled.
- **Wall-clock durations.** Span durations come from two wall-clock readings; a clock adjustment during a
  span would corrupt it. A monotonic clock should be used for durations.
- **No batching or retry of exports.** One HTTP request to the collector per service request; if it fails
  the spans are lost. A real exporter buffers and batches.
- **One collector.** Tail sampling needs all spans of a trace in one place. With several collectors that
  requires routing by trace id, which is not implemented.
- **A trace is "finished" after 300 ms of silence.** A trace with a longer pause in it is decided early
  and its late spans follow the decision. Late spans of a dropped trace are lost even if they contain an
  error.
- **`tracestate` is not implemented**, and of the baggage header only the `fault` entry is understood.
- **The HTTP servers written for Rust and Ruby** handle what this system sends and nothing more: no
  keep-alive, no request bodies, no chunked encoding.
- **The TypeScript node's sleep is imprecise.** Node's timers can fire up to a millisecond early or late, so
  its 1 ms of "work" is the least exact of the six.
- **The TypeScript node is not type-checked.** Node runs it by stripping the types. Checking it needs
  `@types/node`, which is not installed here.
- **The clock-offset method** assumes symmetric delays and a call graph that is a tree.
- **Each experiment was run once**, without confidence intervals.
- **The first-version parser results cannot be regenerated** from the current code. The file was recorded
  at the time; the corrections are visible in each parser's source as a comment at the trim.

## What was not run

- Docker Compose and the CI workflow: written, never executed.
- The W3C's own trace-context conformance suite.
- OpenTelemetry, Jaeger, Zipkin or any other real tracing system; nothing here was checked for
  interoperability with them beyond following the header format.
- macOS and Windows. The Rust node reads `/dev/urandom` and will not work on Windows.
- More than six services, more than four concurrent clients, more than a few thousand requests per run.
- Any service doing real work.

## Reproducing the numbers

```bash
make build
python experiments/run_all.py     # about four minutes; writes results/*.json
python scripts/report.py          # redraws results/figures/*.png
```

| File | Experiment | Findings |
|---|---|---|
| `results/conformance_first_versions.json` | recorded before the parsers were corrected | 1 |
| `results/conformance.json` | `experiments/exp_conformance.py` | 1 |
| `results/propagation.json` | `experiments/exp_propagation.py` | 2, 3, 4 |
| `results/sampling.json` | `experiments/exp_sampling.py` | 5 |
| `results/rootcause.json` | `experiments/exp_rootcause.py` | 6 |
| `results/skew.json` | `experiments/exp_skew.py` | 7 |
| `results/collector.json` | `experiments/exp_collector.py` | 8 |

Trace ids, faults and generated headers are fixed by seeds. Latencies vary from run to run.
[docs/experiments.md](docs/experiments.md) gives each experiment's setup.

## Layout

```text
spec/                 SPEC.md, traceparent_vectors.txt (54 shared vectors)
go/trace/             Go trace library
go/cmd/tracenode/     Go service node
go/cmd/collector/     collector: buffering, tail sampling, stats
services/python/      Python node
services/java/        Java node and its test program
services/typescript/  TypeScript node
services/rust/        Rust node, with its own HTTP server and client
services/ruby/        Ruby node, with its own HTTP server
tracekit/             Python: process harness, load generator, fuzzer, analysis, clock offsets
sql/                  schema.sql (table and three views), analysis.sql (seven named reports)
tests/                pytest: conformance across languages, the live system, collector, analysis
experiments/          one script per experiment
scripts/              report.py (figures), make_vectors.py, demo.sh
results/              JSON written by the experiments, figures
docs/                 design, experiments
```

## Testing

`make test` runs all of it.

| Suite | Tests | What it covers |
|---|---|---|
| Go (`go test`) | 16 | Trace library on the shared vectors; collector with a fake clock: idle detection, each keep reason, late spans, buffer limit, bad input |
| Rust (`cargo test`) | 8 | Shared vectors, multi-byte input never panics, ids, baggage, bucket |
| TypeScript (`node --test`) | 7 | Shared vectors, ids, baggage, bucket, span encoding |
| Java (main-based) | 8 | Shared vectors, the custom strip, ids, baggage, bucket without overflow |
| Ruby (minitest) | 8 | Shared vectors, anchoring across newlines, ids, baggage, bucket |
| Python (`pytest`) | 57 | All six parsers on the vectors and against each other; the six-language system as real processes (tree shape, faults, baggage across every hop, unsampled and invalid contexts); every language as root and leaf; the collector process; SQL reports and offset estimation on hand-made spans |
| **Total** | **104** | |

## References

- W3C. *Trace Context.* Recommendation, 2021.
- W3C. *Baggage.* Recommendation.
- Sigelman et al. *Dapper, a Large-Scale Distributed Systems Tracing Infrastructure.* Google, 2010.
- Kaldor et al. *Canopy: An End-to-End Performance Tracing and Analysis System.* SOSP 2017.
- McKeeman. *Differential Testing for Software.* Digital Technical Journal, 1998.
- Nagle. *Congestion Control in IP/TCP Internetworks.* RFC 896, 1984. The algorithm behind finding 3.
- Mills. *Network Time Protocol.* RFC 5905. The symmetric-delay offset estimate used in finding 7.

## License

MIT
