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
