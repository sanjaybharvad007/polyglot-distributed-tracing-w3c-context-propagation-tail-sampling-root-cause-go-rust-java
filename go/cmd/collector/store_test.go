package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"
)

type clock struct{ t time.Time }

func (c *clock) now() time.Time          { return c.t }
func (c *clock) advance(d time.Duration) { c.t = c.t.Add(d) }

// tid builds a trace id whose sampling bucket (first eight hex characters, modulo 100) is `bucket`.
func tid(n, bucket int) string { return fmt.Sprintf("%08x%024x", bucket, n+1) }

func line(trace string, span int, status string, durationUS int64) string {
	return fmt.Sprintf(`{"trace_id":"%s","span_id":"%016x","parent_id":"","service":"svc","kind":"server","peer":"","start_us":1000,"end_us":%d,"status":"%s"}`+"\n",
		trace, span+1, 1000+durationUS, status)
}

func setup(p Policy) (*Store, *bytes.Buffer, *clock) {
	c := &clock{time.Unix(1_700_000_000, 0)}
	out := &bytes.Buffer{}
	if p.Idle == 0 {
		p.Idle = 300 * time.Millisecond
	}
	return NewStore(p, out, c.now), out, c
}

func written(t *testing.T, out *bytes.Buffer) []Span {
	var spans []Span
	for _, l := range strings.Split(strings.TrimSpace(out.String()), "\n") {
		if l == "" {
			continue
		}
		var s Span
		if err := json.Unmarshal([]byte(l), &s); err != nil {
			t.Fatalf("output line is not JSON: %q", l)
		}
		spans = append(spans, s)
	}
	return spans
}

func TestTraceIsHeldUntilItHasBeenQuiet(t *testing.T) {
	s, out, c := setup(Policy{Mode: "all"})
	s.AddBatch(strings.NewReader(line(tid(1, 0), 1, "ok", 10)))
	c.advance(200 * time.Millisecond)
	s.AddBatch(strings.NewReader(line(tid(1, 0), 2, "ok", 10))) // resets the quiet period
	c.advance(200 * time.Millisecond)
	if n := s.Sweep(); n != 0 || out.Len() != 0 {
		t.Fatalf("decided %d traces after 200 ms of quiet; idle is 300 ms", n)
	}
	c.advance(100 * time.Millisecond)
	if n := s.Sweep(); n != 1 || len(written(t, out)) != 2 {
		t.Fatalf("decided %d, wrote %d spans", n, len(written(t, out)))
	}
	if st := s.Stats(); st.Buffered != 0 || st.MaxBuffered != 1 || st.MaxSpansHeld != 2 || st.TracesKept != 1 {
		t.Fatalf("stats %+v", st)
	}
}

func TestTailKeepsEveryErrorTrace(t *testing.T) {
	s, out, _ := setup(Policy{Mode: "tail", KeepPercent: 0})
	for i := 0; i < 50; i++ {
		status := "ok"
		if i%10 == 0 {
			status = "error"
		}
		s.AddBatch(strings.NewReader(line(tid(i, 50), 1, "ok", 10) + line(tid(i, 50), 2, status, 10)))
	}
	s.Flush()
	spans := written(t, out)
	if len(spans) != 10 {
		t.Fatalf("wrote %d spans, want both spans of each of the 5 error traces", len(spans))
	}
	for _, sp := range spans {
		if sp.Reason != "error" {
			t.Fatalf("reason %q", sp.Reason)
		}
	}
	if st := s.Stats(); st.TracesDropped != 45 || st.KeptByReason["error"] != 5 {
		t.Fatalf("stats %+v", st)
	}
}

func TestTailKeepsSlowTracesAtTheThreshold(t *testing.T) {
	s, _, _ := setup(Policy{Mode: "tail", SlowUS: 50_000})
	s.AddBatch(strings.NewReader(line(tid(1, 99), 1, "ok", 49_999) + line(tid(2, 99), 1, "ok", 50_000) + line(tid(3, 99), 1, "ok", 10) + line(tid(3, 99), 2, "ok", 80_000)))
	s.Flush()
	if st := s.Stats(); st.KeptByReason["slow"] != 2 || st.TracesDropped != 1 {
		t.Fatalf("stats %+v", st)
	}
}

func TestTailSamplesTheRestByTraceID(t *testing.T) {
	s, _, _ := setup(Policy{Mode: "tail", KeepPercent: 7})
	for bucket := 0; bucket < 100; bucket++ {
		s.AddBatch(strings.NewReader(line(tid(bucket, bucket), 1, "ok", 10)))
	}
	s.Flush()
	if st := s.Stats(); st.KeptByReason["sampled"] != 7 || st.TracesDropped != 93 {
		t.Fatalf("buckets 0..6 of 100 should be kept: %+v", st)
	}
}

func TestErrorWinsOverSlowAndSampled(t *testing.T) {
	p := Policy{Mode: "tail", SlowUS: 5, KeepPercent: 100}
	if r := p.Reason(tid(1, 0), []Span{{Status: "ok", EndUS: 100}, {Status: "error", EndUS: 100}}); r != "error" {
		t.Fatalf("reason %q", r)
	}
	if r := p.Reason(tid(1, 0), []Span{{Status: "ok", EndUS: 100}}); r != "slow" {
		t.Fatalf("reason %q", r)
	}
	if r := (Policy{Mode: "all"}).Reason(tid(1, 99), nil); r != "all" {
		t.Fatalf("reason %q", r)
	}
}

func TestLateSpansFollowTheirTracesDecision(t *testing.T) {
	s, out, _ := setup(Policy{Mode: "tail"})
	s.AddBatch(strings.NewReader(line(tid(1, 99), 1, "error", 10) + line(tid(2, 99), 1, "ok", 10)))
	s.Flush()
	s.AddBatch(strings.NewReader(line(tid(1, 99), 2, "ok", 10) + line(tid(2, 99), 2, "error", 10)))
	s.Flush()
	spans := written(t, out)
	if len(spans) != 2 || spans[1].SpanID != fmt.Sprintf("%016x", 3) || spans[1].Reason != "error" {
		t.Fatalf("the late span of the kept trace should be written, the late span of the dropped trace not: %+v", spans)
	}
	if st := s.Stats(); st.LateSpans != 2 || st.TracesDecided != 2 {
		t.Fatalf("stats %+v", st)
	}
}

func TestBufferLimitDecidesTheOldestTraceEarly(t *testing.T) {
	s, out, c := setup(Policy{Mode: "all", MaxTraces: 3})
	for i := 0; i < 5; i++ {
		s.AddBatch(strings.NewReader(line(tid(i, 0), 1, "ok", 10)))
		c.advance(time.Millisecond)
	}
	st := s.Stats()
	if st.Buffered != 3 || st.ForcedEarly != 2 {
		t.Fatalf("stats %+v", st)
	}
	s.Sweep() // flushes the writer; nothing else is idle yet
	spans := written(t, out)
	if len(spans) != 2 || spans[0].TraceID != tid(0, 0) || spans[1].TraceID != tid(1, 0) {
		t.Fatalf("the two oldest traces should have been written: %+v", spans)
	}
}

func TestInvalidSpansAreCountedAndSkipped(t *testing.T) {
	s, _, _ := setup(Policy{Mode: "all"})
	good := line(tid(1, 0), 1, "ok", 10)
	bad := []string{
		"not json\n",
		strings.Replace(good, tid(1, 0), "ABC", 1), // trace id
		strings.Replace(good, `"status":"ok"`, `"status":"fine"`, 1),
		strings.Replace(good, `"kind":"server"`, `"kind":"internal"`, 1),
		strings.Replace(good, `"start_us":1000`, `"start_us":999999`, 1), // ends before it starts
		strings.Replace(good, `"service":"svc"`, `"service":""`, 1),
	}
	if n := s.AddBatch(strings.NewReader(strings.Join(bad, "") + "\n" + good)); n != 1 {
		t.Fatalf("accepted %d spans, want 1", n)
	}
	if st := s.Stats(); st.SpansInvalid != int64(len(bad)) || st.SpansReceived != 1 {
		t.Fatalf("stats %+v", st)
	}
}

func TestSpansOfOneTraceAreWrittenTogether(t *testing.T) {
	s, out, c := setup(Policy{Mode: "all"})
	for round := 0; round < 3; round++ { // spans of three traces arrive interleaved
		for tr := 0; tr < 3; tr++ {
			s.AddBatch(strings.NewReader(line(tid(tr, 0), round, "ok", 10)))
		}
	}
	c.advance(time.Second)
	s.Sweep()
	spans := written(t, out)
	if len(spans) != 9 {
		t.Fatalf("%d spans", len(spans))
	}
	for i, sp := range spans {
		if sp.TraceID != tid(i/3, 0) {
			t.Fatalf("span %d belongs to %s; traces should be contiguous and in id order", i, sp.TraceID)
		}
	}
}
