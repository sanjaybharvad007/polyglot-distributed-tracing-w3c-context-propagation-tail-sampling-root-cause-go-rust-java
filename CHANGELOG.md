# Changelog

## 1.0.0

- A written specification for trace context, baggage faults, service behaviour and span format.
- Six service nodes implementing it on their standard libraries: Go, Python, Java, TypeScript, Rust, Ruby.
- 54 shared test vectors and a differential fuzzer that runs all six parsers on the same input.
- Go collector with tail sampling.
- SQL views and reports on DuckDB; latency and error blame; clock-offset estimation; text waterfall.
- Six experiments with results and figures.

### Defects found by the project's own tools and fixed

- All six header parsers accepted invalid headers in their first versions (default trim functions).
- The Python node replied in two writes, costing its caller about 42 ms per request.
- The Java node did the same, costing a Java caller about 44 ms per request.
- Sampling choices and fault choices used the same part of the trace id and were perfectly correlated.
