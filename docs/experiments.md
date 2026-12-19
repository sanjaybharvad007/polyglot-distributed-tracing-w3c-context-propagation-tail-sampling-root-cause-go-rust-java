# Experiments

Everything runs as real processes on one machine with 2 cores: six service nodes, the collector, and a
Python load generator. Each node sleeps 1 ms per request unless stated.

## Conformance (`exp_conformance.py`)

100,000 generated headers, each node in `parse` mode. `results/conformance_first_versions.json` holds the
same comparison on 20,000 headers for the parsers as first written. That file was recorded before the
parsers were corrected and cannot be regenerated from the current code; the commit that corrects each
parser shows what changed.

## Propagation (`exp_propagation.py`)

- Integrity: 3,000 requests from 4 clients through the default system after 100 warm-up requests.
- Hop cost: for each language, two nodes of that language with `work_ms=0`. 300 warm-up requests, then
  3 x 300 measured, once with `tracing=0` and once with tracing on. Sequential, one client.
- Stall: the default system, 400 requests, with the Python node started with `split_reply=1` and without.

## Sampling (`exp_sampling.py`)

2,000 requests from 4 clients: 1,000 with `fault=notify:error:8:0` and 1,000 with
`fault=pricing:latency:10:40`. The same trace ids are sent in each of the four runs. A trace counts as
slow if the client measured 30 ms or more, and as kept whole if all 11 of its spans were stored.

## Root cause (`exp_rootcause.py`)

For each of the six services, 300 requests with a latency fault (20% of traces, 40 ms) and 300 with an
error fault (20%). The analysis is given only the spans of that batch.

## Clock skew (`exp_skew.py`)

Each service gets an offset drawn from -250..250 ms (seed 7). 400 requests. Repeated with no offsets as a
control.

## Collector (`exp_collector.py`)

400 ready-made batches of 100 traces of 11 spans each (440,000 spans), posted by two Python threads. 2% of
traces contain an error. Once in `all` mode and once in `tail` mode with `keep_percent=5`.
