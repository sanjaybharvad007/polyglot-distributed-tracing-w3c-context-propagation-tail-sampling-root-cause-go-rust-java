package main

import (
	"bufio"
	"encoding/json"
	"io"
	"sort"
	"strconv"
	"sync"
	"time"
)

// Span is one line of a batch sent by a service.
type Span struct {
	TraceID  string `json:"trace_id"`
	SpanID   string `json:"span_id"`
	ParentID string `json:"parent_id"`
	Service  string `json:"service"`
	Kind     string `json:"kind"`
	Peer     string `json:"peer"`
	StartUS  int64  `json:"start_us"`
	EndUS    int64  `json:"end_us"`
	Status   string `json:"status"`
	Reason   string `json:"keep_reason,omitempty"` // added by the collector when the span is written
}

// Policy decides which traces are kept.
type Policy struct {
	Mode        string        // "all" keeps everything; "tail" decides per finished trace
	Idle        time.Duration // a trace is finished when no span has arrived for this long
	SlowUS      int64         // tail: keep traces whose longest span is at least this long; 0 disables
	KeepPercent int           // tail: of the remaining traces keep this share, chosen by trace id
	MaxTraces   int           // decide the oldest trace early when more than this many are buffered; 0 = no limit
}

// Stats are counters since start.
type Stats struct {
	SpansReceived int64            `json:"spans_received"`
	SpansWritten  int64            `json:"spans_written"`
	SpansInvalid  int64            `json:"spans_invalid"`
	LateSpans     int64            `json:"late_spans"` // arrived after their trace was decided
	TracesDecided int64            `json:"traces_decided"`
	TracesKept    int64            `json:"traces_kept"`
	KeptByReason  map[string]int64 `json:"kept_by_reason"`
	TracesDropped int64            `json:"traces_dropped"`
	ForcedEarly   int64            `json:"forced_early"`
	Buffered      int              `json:"buffered_traces"`
	MaxBuffered   int              `json:"max_buffered_traces"`
	MaxSpansHeld  int              `json:"max_buffered_spans"`
}

type pending struct {
	spans    []Span
	lastSeen time.Time
}

// Store buffers spans by trace until the trace is finished, then keeps or drops the whole trace.
type Store struct {
	mu        sync.Mutex
	policy    Policy
	now       func() time.Time
	out       *bufio.Writer
	traces    map[string]*pending
	decided   map[string]string // trace id -> reason kept, or "" if dropped; so late spans follow their trace
	decidedQ  []string          // order of decision, to bound the map
	spansHeld int
	stats     Stats
}

const decisionMemory = 200_000

func NewStore(policy Policy, out io.Writer, now func() time.Time) *Store {
	return &Store{policy: policy, now: now, out: bufio.NewWriterSize(out, 1<<16), traces: map[string]*pending{}, decided: map[string]string{},
		stats: Stats{KeptByReason: map[string]int64{}}}
}

func validID(s string, n int) bool {
	if len(s) != n {
		return false
	}
	for i := 0; i < len(s); i++ {
		if c := s[i]; !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

func (sp *Span) valid() bool {
	return validID(sp.TraceID, 32) && validID(sp.SpanID, 16) && (sp.ParentID == "" || validID(sp.ParentID, 16)) &&
		sp.Service != "" && (sp.Kind == "server" || sp.Kind == "client") && (sp.Status == "ok" || sp.Status == "error") && sp.EndUS >= sp.StartUS
}

// AddBatch takes the body of one POST: one JSON span per line. It returns how many spans were accepted.
func (s *Store) AddBatch(body io.Reader) int {
	scanner := bufio.NewScanner(body)
	scanner.Buffer(make([]byte, 64*1024), 1<<20)
	accepted := 0
	s.mu.Lock()
	defer s.mu.Unlock()
	for scanner.Scan() {
		line := scanner.Bytes()
		if len(line) == 0 {
			continue
		}
		var span Span
		if err := json.Unmarshal(line, &span); err != nil || !span.valid() {
			s.stats.SpansInvalid++
			continue
		}
		s.stats.SpansReceived++
		accepted++
		if reason, done := s.decided[span.TraceID]; done {
			s.stats.LateSpans++
			if reason != "" {
				s.write(span, reason)
			}
			continue
		}
		p := s.traces[span.TraceID]
		if p == nil {
			p = &pending{}
			s.traces[span.TraceID] = p
		}
		p.spans = append(p.spans, span)
		p.lastSeen = s.now()
		s.spansHeld++
	}
	if len(s.traces) > s.stats.MaxBuffered {
		s.stats.MaxBuffered = len(s.traces)
	}
	if s.spansHeld > s.stats.MaxSpansHeld {
		s.stats.MaxSpansHeld = s.spansHeld
	}
	for s.policy.MaxTraces > 0 && len(s.traces) > s.policy.MaxTraces {
		s.decide(s.oldest())
		s.stats.ForcedEarly++
	}
	return accepted
}

func (s *Store) oldest() string {
	var id string
	var when time.Time
	for trace, p := range s.traces {
		if id == "" || p.lastSeen.Before(when) || (p.lastSeen.Equal(when) && trace < id) {
			id, when = trace, p.lastSeen
		}
	}
	return id
}

// Sweep decides every trace that has been quiet for the idle time. Call it periodically.
func (s *Store) Sweep() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	cutoff := s.now().Add(-s.policy.Idle)
	var ready []string
	for id, p := range s.traces {
		if !p.lastSeen.After(cutoff) {
			ready = append(ready, id)
		}
	}
	sort.Strings(ready) // a deterministic order of output
	for _, id := range ready {
		s.decide(id)
	}
	_ = s.out.Flush()
	return len(ready)
}

// Flush decides everything still buffered, finished or not.
func (s *Store) Flush() {
	s.mu.Lock()
	defer s.mu.Unlock()
	ids := make([]string, 0, len(s.traces))
	for id := range s.traces {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	for _, id := range ids {
		s.decide(id)
	}
	_ = s.out.Flush()
}

// Reason returns why a trace would be kept, or "" to drop it.
func (p Policy) Reason(traceID string, spans []Span) string {
	if p.Mode != "tail" {
		return "all"
	}
	var longest int64
	for _, sp := range spans {
		if sp.Status == "error" {
			return "error"
		}
		if d := sp.EndUS - sp.StartUS; d > longest {
			longest = d
		}
	}
	if p.SlowUS > 0 && longest >= p.SlowUS {
		return "slow"
	}
	// The first eight characters, not the last: the services use the last eight to decide which traces a
	// fault applies to, and the two choices must not be the same choice.
	if v, err := strconv.ParseUint(traceID[0:8], 16, 32); err == nil && int(v%100) < p.KeepPercent {
		return "sampled"
	}
	return ""
}

func (s *Store) decide(id string) {
	p := s.traces[id]
	if p == nil {
		return
	}
	delete(s.traces, id)
	s.spansHeld -= len(p.spans)
	reason := s.policy.Reason(id, p.spans)
	s.decided[id] = reason
	s.decidedQ = append(s.decidedQ, id)
	if len(s.decidedQ) > decisionMemory {
		delete(s.decided, s.decidedQ[0])
		s.decidedQ = s.decidedQ[1:]
	}
	s.stats.TracesDecided++
	if reason == "" {
		s.stats.TracesDropped++
		return
	}
	s.stats.TracesKept++
	s.stats.KeptByReason[reason]++
	for _, sp := range p.spans {
		s.write(sp, reason)
	}
}

func (s *Store) write(sp Span, reason string) {
	sp.Reason = reason
	line, _ := json.Marshal(sp)
	_, _ = s.out.Write(line)
	_ = s.out.WriteByte('\n')
	s.stats.SpansWritten++
}

func (s *Store) Stats() Stats {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := s.stats
	out.Buffered = len(s.traces)
	out.KeptByReason = map[string]int64{}
	for k, v := range s.stats.KeptByReason {
		out.KeptByReason[k] = v
	}
	return out
}
